// SPDX-License-Identifier: GPL-2.0-only
// Test the real ioctl, lifetime, retirement and DMA ownership paths in userspace.
// Only register access, time and kernel services are mocked. No device access.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <fcntl.h>
#include <linux/pci_regs.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include "hawkeye_m6_abi.h"
#include "m6_ioctl.h"
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64, dma_addr_t;
struct pci_dev { u16 vendor,device,command; u32 id; };
struct file { int f_flags; };
struct inode { int ignored; };
#define __iomem
#define __user
#define U16_MAX UINT16_MAX
#define U32_MAX UINT32_MAX
#define M6_IMAGE_BASE_ID "1234567887654321000000000000000000000000000000000000000000000000"
#define M6_SOF_SHA256 "0000000000000000000000000000000000000000000000000000000000000000"
#define M6_TOKEN_HI 0x12345678u
#define M6_TOKEN_LO 0x87654321u
#define NSEC_PER_SEC 1000000000ull
static pthread_mutex_t gate=PTHREAD_MUTEX_INITIALIZER;
#define mutex_lock(x) assert(!pthread_mutex_lock(x))
#define mutex_unlock(x) assert(!pthread_mutex_unlock(x))
#define nonseekable_open(i,f) 0
#define pci_channel_offline(p) false
static u32 config_bar;
#define pci_bus_address(p,reg) 0xdf200000U
#define pci_read_config_dword(p,reg,v) (*(v)=(reg)==PCI_BASE_ADDRESS_0 ? config_bar : (p)->id,0)
#define pci_read_config_word(p,reg,v) (*(v)=(p)->command,0)
#define readl(x) (*(u32 *)(x))
#define read_poll_timeout(op,v,cond,d,t,first,c,a) ((v)=op(c,a),(cond)?0:-ETIMEDOUT)
#define rd(c,addr) readl((c)->bar+BAR_SHIFT+(addr))
#define u64_to_user_ptr(x) ((void *)(uintptr_t)(x))
static int copy_fault;
#define copy_from_user(d,s,n) (copy_fault==1 ? 1 : (memcpy(d,s,n),0))
#define copy_to_user(d,s,n) (copy_fault==(n==sizeof(struct m6_buffer)?3:2) ? 1 : (memcpy(d,s,n),0))
#define cpu_to_le32(v) (v)
#define le32_to_cpu(v) (v)
#define dma_wmb() ((void)0)
#define dma_rmb() ((void)0)
#define WRITE_ONCE(x,v) ((x)=(v))
#define READ_ONCE(x) (x)
#define memzero_explicit(p,n) memset(p,0,n)
#define usleep_range(x,y) ((void)0)
#define pci_dev_get(p) ((void)0)
#define __module_get(x) ((void)0)
#define dev_err(...) ((void)0)
static void *memchr_inv(void *base,int c,size_t n) {
    u8 *s=base;
    while(n--) { if (*s!=c) return s; ++s; }
    return NULL;
}
static u64 simulated_time;
static u64 ktime_get_ns(void) { return simulated_time+=1000000; }
static u64 wall=100, uptime=100;
static u64 ktime_get_real_seconds(void) { return wall; }
static u64 ktime_get_boottime_seconds(void) { return uptime; }
#define min_t(t,a,b) ((t)(a)<(t)(b)?(a):(b))
static unsigned long valid_until=1000;
#include "types.inc"
static struct card device,*endpoint=&device;
static struct pci_dev pci;
static int fault;
static unsigned arms,parks,wakes,writes,freed;
#define pci_get_drvdata(p) (&device)
#define pci_set_drvdata(p,d) ((void)0)
#define pci_iounmap(p,q) ((void)0)
#define pci_release_region(p,q) ((void)0)
#define pci_disable_device(p) (++writes)
#define pci_write_config_word(p,r,v) (writes++, (p)->command=(v), fault==11)
#define free_dma(c) (++freed)
#define kfree(c) ((void)0)
static u32 regs[1024];
static u8 input[6][256], output[6][256];
#define cptr (&device)
#define R(addr) rd(cptr,addr)
static bool live_ids(struct pci_dev *p) {return p->id==0xa1491172 && p->vendor==0x1172 && p->device==0xa149;}
static bool native_gen3x1(struct pci_dev *p) {return fault!=10;}
static int boot_status(struct card *c,u32 *s,u32 *d) {
    *s=0x03c708fb; *d=0;
    return fault==1 ? -EIO : 0;
}
static void pci_clear_master(struct pci_dev *p) {
    writes++;
    if (fault==6) return;
    p->command=2;
    if (R(0x8f8)==0x41524d36) R(0x8f8)=0x41524d56;
}
static void pci_set_master(struct pci_dev *p) {
    if (fault==3) return;
    p->command=6;
    if (R(0x8f8)==0x41524d06) R(0x8f8)=0x41524d26;
    if (R(0x8f8)==0x41524d56 && fault!=9) R(0x8f8)=0x41524d76;
}
static void head(u32 seq) {
    R(HK_M6_REG_HEAD_STATE)=HK_M6_HEAD_NEEDS_DEST;
    R(HK_M6_REG_HEAD_SLOT)=seq%6;
    R(HK_M6_REG_HEAD_STREAM)=101;
    R(HK_M6_REG_HEAD_PERSONA)=1;
    R(HK_M6_REG_HEAD_SEQUENCE)=seq;
    R(HK_M6_REG_HEAD_COOKIE)=seq+1;
    R(HK_M6_REG_HEAD_LENGTH)=20;
    R(HK_M6_REG_HEAD_LINES)=1;
}
static void wr(struct card *c, u32 addr, u32 value) {
    if (addr==0x8f8) {
        if(value==0x41524d31) {
            assert(pci.command==2 && ++arms==1);
            R(addr)=fault==2 ? 0x41524d02 : 0x41524d06;
            R(HK_M6_REG_DRAIN)=30;
        } else if (value==0x5041524b) {
            assert(pci.command==6 && c->sent==c->retired && !R(HK_M6_REG_OCCUPIED));
            parks++;
            if(fault!=5) R(addr)=0x41524d36;
        } else {
            assert(pci.command==6 && R(addr)==0x41524d76 && value==0x57414b45);
            wakes++;
            if(fault!=7) R(addr)=0x41524d26;
        }
        return;
    }
    assert(pci.command==6 && R(0x8f8)==0x41524d26);
    R(addr)=value;
    if(addr==HK_M6_REG_REPLY_POP) R(HK_M6_REG_STATUS)=0;
    if(addr!=HK_M6_REG_GO) return;
    if(fault==12) config_bar=0;
    u32 seq=R(HK_M6_REG_STAGE_SEQUENCE), slot=seq%6;
    assert(R(HK_M6_REG_STAGE_SLOT)==slot);
    R(HK_M6_REG_REPLY)=value&~255u;
    R(HK_M6_REG_REPLY_SLOT)=slot;
    R(HK_M6_REG_STATUS)=HK_M6_STATUS_REPLY_VALID;
    switch(value&255) {
    case HK_M6_OP_RESERVE_UPLOAD:
        assert(seq==c->sent);
        R(HK_M6_REG_OCCUPIED)|=1u<<slot;
        if (seq==c->retired && fault!=4) head(seq);
        break;
    case HK_M6_OP_SET_DEST:
        assert(seq==c->retired);
        memcpy(output[slot],input[slot],20);
        memcpy(output[slot]+32,&(u32){seq+1},4);
        if(fault==8) output[slot][36]=0;
        R(HK_M6_REG_HEAD_STATE)=HK_M6_HEAD_ACK_READY;
        break;
    case HK_M6_OP_ACK:
        assert(seq==c->retired);
        R(HK_M6_REG_OCCUPIED)&=~(1u<<slot);
        R(HK_M6_REG_HEAD_STATE)=0;
        if (c->sent!=seq+1) head(seq+1);
        break;
    default: assert(0);
    }
}
#include "ops.inc"
static void init(void) {
    memset(&device,0,sizeof(device)); memset(regs,0,sizeof(regs));
    copy_fault=fault=0; arms=parks=wakes=writes=freed=0; valid_until=boot_deadline=1000;
    wall=uptime=100; endpoint=&device;
    config_bar = 0xdf200000U;
    pci=(struct pci_dev){0x1172,0xa149,2,0xa1491172};
    device.pdev=&pci; device.bar=(u8*)regs;
    for(unsigned i=0;i<6;i++) {
        device.slots[i].input=(struct dma_area){input[i],4096+4096*i,256};
        device.slots[i].output=(struct dma_area){output[i],65536+4096*i,256};
    }
    regs[0]=0x48454e44; regs[0x800/4]=0x48434d31;
    R(HK_M6_REG_MAGIC)=HK_M6_MAGIC; R(HK_M6_REG_VERSION)=HK_M6_VERSION;
    R(HK_M6_REG_SLOTS)=6; R(0x8e8)=M6_TOKEN_LO; R(0x8f0)=M6_TOKEN_HI;
    R(HK_M6_REG_DRAIN)=1; R(HK_M6_REG_ACTIVE_PERSONA)=1; R(HK_M6_REG_ACTIVE_STREAM)=101;
    R(M6_ARM_OFFSET)=M6_ARM_READY;
    assert(!identity(cptr,M6_ARM_READY) && !arms);
}
static struct file a,b;
#define OPEN(f) m6_stream_open(NULL,&f)
#define CLOSE(f) stream_release(NULL,&f)
static long submit(struct file *f,u32 seq) {
    u8 bytes[64]={0};
    memcpy(bytes,&seq,4);
    struct m6_buffer msg={.sequence=seq,.bytes=64,.user_address=(uintptr_t)bytes};
    return stream_ioctl(f,M6_QUEUE,(unsigned long)&msg);
}
static long collect(struct file *f,u32 seq) {
    u32 data[8]={0};
    struct m6_buffer msg={.sequence=seq,.bytes=32,.user_address=(uintptr_t)data};
    int rc=stream_ioctl(f,M6_TAKE,(unsigned long)&msg);
    if(!rc) assert(data[0]==seq && msg.cookie==seq+1 && msg.bytes==20);
    return rc;
}
/* Hold each winning file until every contestant has tried to open. */
#define CLIENTS 8
#define ROUNDS 1000
static pthread_barrier_t round_gate;
static void *compete(void *data) {
    struct file local={0};
    for (int i=0; i<ROUNDS; i++) {
        pthread_barrier_wait(&round_gate);
        int rc=OPEN(local);
        assert(rc==0 || rc==-EBUSY);
        pthread_barrier_wait(&round_gate);
        if (!rc) {
            assert(!submit(&local,i));
            assert(!collect(&local,i));
            CLOSE(local);
        }
        pthread_barrier_wait(&round_gate);
    }
    return NULL;
}
static void contend(void) {
    pthread_t workers[CLIENTS];
    init();
    assert(!pthread_barrier_init(&round_gate,NULL,CLIENTS));
    for(int i=0;i<CLIENTS;i++) assert(!pthread_create(&workers[i],NULL,compete,NULL));
    for(int i=0;i<CLIENTS;i++) assert(!pthread_join(workers[i],NULL));
    assert(!pthread_barrier_destroy(&round_gate));
    assert(device.opens==ROUNDS && device.retired==ROUNDS && parks==ROUNDS &&
           arms==1 && !device.owner && device.parked && !device.quarantined);
    puts("PASS eight concurrent clients, 1000 rounds, one winner per round");
}

int main(void) {
    contend();
    init(); config_bar=0;
    assert(OPEN(a)==-ENODEV && !arms && !device.owner && pci.command==2);
    config_bar=0xdf201000U;
    assert(OPEN(a)==-ENODEV && !arms && !device.owner);
    config_bar=0xdf200004U;
    assert(OPEN(a)==-ENODEV && !arms && !device.owner);
    init(); assert(!OPEN(a)); config_bar=0;
    assert(submit(&a,0)==-ENODEV && !device.sent);
    CLOSE(a);
    assert(device.quarantined && pci.command==2 && !parks && !freed);
    init(); assert(!OPEN(a)); fault=12;
    assert(submit(&a,0)==-ENODEV && device.quarantined && pci.command==2);
    assert(R(HK_M6_REG_STATUS)==HK_M6_STATUS_REPLY_VALID && !device.sent);
    CLOSE(a); assert(!freed && !parks);
    init(); config_bar=0;
    /* One disable balances the earlier enable. No saved command write. */
    assert(restore_command(cptr)==-EIO && writes==1 && pci.command==2);
    assert(checked_poll(cptr,NULL)==U32_MAX);
    puts("PASS loss of BAR during command suppresses reply pop and blocks stale restoration");
    puts("PASS mismatched live BAR blocks first use and DMA, loss during ownership quarantines");
    init(); assert(!OPEN(a)); copy_fault=1;
    assert(submit(&a,0)==-EFAULT && !device.sent); copy_fault=0;
    assert(!submit(&a,0)); copy_fault=2;
    assert(collect(&a,0)==-EFAULT && !device.retired);
    assert(!stream_ioctl(&a,M6_CANCEL,0) && device.retired==1);
    CLOSE(a); assert(!device.quarantined);
    init(); assert(!OPEN(a)); assert(!submit(&a,0)); copy_fault=3;
    assert(collect(&a,0)==-EFAULT && device.quarantined && device.retired==1);
    CLOSE(a); assert(OPEN(b)==-EIO);
    puts("PASS user copy faults before submission, during download and after ACK");
    init();
    for(unsigned i=0;i<SESSION_LIMIT;i+=6) {
        struct file *owner=i%12?&a:&b, *other=i%12?&b:&a;
        assert(!m6_stream_open(NULL,owner));
        assert(m6_stream_open(NULL,other)==-EBUSY && submit(other,i)==-ENODEV);
        if (i) assert(submit(owner,i-1)==-EINVAL);
        for(unsigned j=i;j<i+6;j++) assert(!submit(owner,j));
        assert(stream_ioctl(owner,M6_PARK,0)==-EBUSY);
        for(unsigned j=i;j<i+6;j++) assert(!collect(owner,j));
        assert(!stream_ioctl(owner,M6_PARK,0));
        assert(!stream_ioctl(owner,M6_PARK,0));
        assert(submit(owner,i+6)==-ESHUTDOWN);
        stream_release(NULL,owner);
        assert(!device.owner && pci.command==2 && device.parked && !device.quarantined);
        assert(!memchr_inv(input[0],0,sizeof(input)) && !memchr_inv(output[0],0,sizeof(output)));
    }
    assert(arms==1 && wakes==17999 && parks==18000 && OPEN(a)==-ENOSPC);
    puts("PASS 108000 simulated packets, 18000 opens, 17999 resumes, one activation");
    for (int count=0;count<=6;count++) {
        init(); assert(!OPEN(a));
        for (int j=0;j<count;j++) assert(!submit(&a,j));
        CLOSE(a);
        assert(!device.quarantined && device.retired==(u32)count && device.parked && !OPEN(b));
        CLOSE(b);
    }
    for (int i=1;i<=10;i++) {
        init();
        if (i<=3 || i==10) {
            fault=i; assert(OPEN(a)<0 && !device.owner);
            if (arms) assert(device.quarantined);
            continue;
        }
        assert(!OPEN(a));
        if (i==7 || i==9) {
            CLOSE(a); fault=i; assert(OPEN(b)<0);
        } else {
            fault=i;
            if(i==4 || i==8) assert(!submit(&a,0));
            CLOSE(a);
        }
        assert(device.quarantined && OPEN(b)==-EIO && !device.owner);
    }
    init(); valid_until=99; assert(OPEN(a)==-EACCES && !arms);
    init(); pci.id=UINT32_MAX; assert(OPEN(a)==-ENODEV && !arms);
    init(); R(HK_M6_REG_OCCUPIED)=1; assert(OPEN(a)<0 && !arms);
    init(); assert(!OPEN(a)); assert(!submit(&a,0));
    R(HK_M6_REG_HEAD_COOKIE)=88; assert(collect(&a,0)==-EPROTO);
    CLOSE(a); assert(device.quarantined && OPEN(b)==-EIO);
    for (int count=0;count<=6;count++) {
        init(); assert(!OPEN(a));
        for(int j=0;j<count;j++) assert(!submit(&a,j));
        assert(!stream_ioctl(&a,M6_CANCEL,0));
        assert(device.parked && !device.quarantined && device.retired==(u32)count);
        assert(submit(&a,count)==-ESHUTDOWN);
        CLOSE(a); assert(!OPEN(b)); CLOSE(b);
    }
    init(); assert(!OPEN(a)); fault=4; assert(!submit(&a,0));
    assert(stream_ioctl(&a,M6_CANCEL,0)<0 && device.quarantined);
    CLOSE(a); assert(OPEN(b)==-EIO);
    init(); wall=1; uptime=1000; assert(OPEN(a)==-EACCES && effective_expiry()==1);
    init(); assert(!OPEN(a)); uptime=1000; assert(submit(&a,0)==-EACCES); CLOSE(a);
    init(); assert(!OPEN(a)); assert(!submit(&a,0)); pci.id=UINT32_MAX;
    stream_remove(&pci);
    assert(!writes && !freed && device.quarantined && !endpoint);
    assert(OPEN(b)==-ENODEV);
    init(); assert(!OPEN(a)); assert(!submit(&a,0)); CLOSE(a);
    assert(device.parked);
    writes=0; pci.id=UINT32_MAX; stream_remove(&pci);
    assert(!writes && !freed && device.quarantined);
    init(); assert(!OPEN(a)); assert(!submit(&a,0)); CLOSE(a);
    fault=11; stream_remove(&pci);
    assert(!freed && device.quarantined);
    init(); assert(!OPEN(a)); CLOSE(a); stream_remove(&pci);
    assert(freed==1 && !device.quarantined && pci.command==0);
    puts("PASS explicit cancel 0..6, cancel fault, rollback, active/parked removal and restoration failure");
    puts("PASS process loss at 0..6 owners, timeout, corrupt marker, stale ID, wrong cookie and admission failures");
}

#ifdef BRIDGE_TEST
/* In-process ABI adapter for test_bridge.py. Never linked into the module. */
void bridge_reset(void) { init(); a.f_flags=O_NONBLOCK; }
int bridge_open(void) { return OPEN(a); }
int bridge_close(void) { return CLOSE(a); }
unsigned bridge_opens(void) { return device.opens; }
unsigned bridge_done(void) { return device.retired; }
unsigned bridge_activations(void) { return arms; }
unsigned bridge_quarantined(void) { return device.quarantined; }
int bridge_ioctl(unsigned int cmd, void *arg, unsigned int size) {
    if (size!=_IOC_SIZE(cmd)) return -EINVAL;
    return stream_ioctl(&a,cmd,(unsigned long)arg);
}
#endif
