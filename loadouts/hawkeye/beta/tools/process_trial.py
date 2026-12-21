"""Operator-only, one authorized camera case per invocation. No recovery or reprogramming.

Requires an already paired SDK, an operator-held reservation and a granted host.
The parent never acquires a stream descriptor. Each job executes in a fresh Python
interpreter. No next case is launched, even on success.
"""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import subprocess
import sys
from time import monotonic, time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from handoff import Process, Snapshot, check_handoff, check_overlap, require

MP4 = "5d244aef456f6e8f3b92a94a9a9c61edabcd7a37014b4096ecef0f81c000b508"
CASES = ("first", "normal", "cancel", "abrupt", "successor")
OVERLAP = ("normal", "cancel", "abrupt")

# Pause just after the standard API has successfully submitted its first
# command. No inherited device FD. The child owns its entire open/close path.
WORKER = r"""
import hashlib,json,os,select,signal,sys,time
from pathlib import Path
kit,expected,out,mode=sys.argv[1:]
if hashlib.sha256(open(kit,'rb').read()).hexdigest()!=expected:
    raise RuntimeError('changed SDK')
sys.path.insert(0,kit)
from hawkeye import cli,device,paired
if not paired():
    raise RuntimeError('paired kit required')
if mode in ('first','normal','successor'):
    # Retain original completions privately for the two independent decoders.
    get=device.Stream.take
    def record(self,seq):
        data,elapsed=get(self,seq)
        i=seq-self.first
        if not 0<=i<135:
            raise ValueError('camera frame index')
        folder=Path(out).parent
        with (folder/f'frame-{i}.hevc').open('xb') as f:
            f.write(data)
        with (folder/'frames.jsonl').open('a') as log:
            print(json.dumps(dict(index=i,sequence=seq,elapsed_ns=elapsed,
                  sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))),file=log)
        return data,elapsed
    device.Stream.take=record
if mode in ('normal','cancel','abrupt'):
    put=device.Stream.queue
    def first(self,seq,data):
        result=put(self,seq,data)
        device.Stream.queue=put
        deadline=time.monotonic()+1.0
        os.write(1,b'!')
        if not select.select([sys.stdin],[],[],1.0)[0]:
            raise TimeoutError('missed barrier')
        action=sys.stdin.readline().strip()
        if action!=mode or time.monotonic()>=deadline:
            raise TimeoutError('expired or invalid command')
        print('ACK '+action,flush=True)
        if action=='cancel':
            raise KeyboardInterrupt
        if action=='abrupt':
            os.kill(os.getpid(),signal.SIGKILL)
        return result
    device.Stream.queue=first
sys.exit(cli.main(['encode','camera',out,'--json']))
"""


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def save(path, value):
    with path.open("x") as f:
        json.dump(value,f,indent=2)
        f.flush()
        os.fsync(f.fileno())


def snapshot(api, sdk, folder, name):
    st = api.status()
    save(folder/(name+".sdk.json"),asdict(st))
    require(st.state in ("ready","busy"), st.message)
    from hawkeye import device
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    module = device.MODULE.stat().st_ino
    command = device._config(device.PCI/device.BDF,(0x1172,0xa149))
    refs = int((device.MODULE/"refcnt").read_text())
    ident = device.identity
    require(st.firmware == ident.BASE_ID[:16] and st.expires > time(), "firmware or grant")
    busy = st.state=="busy"
    require(command & 7 == (6 if busy else 2) and (refs==1 if busy else refs==0), "owner or PCI command")
    signature = [boot,module,sdk,ident.BUILD_ID,ident.BASE_ID,ident.SOF_SHA256,st.boot_ms]
    # Driver v1 has one fixed, shared frame limit. Its ready status is
    # returned for opens > 0 only after confirming PARKED and drain=30.
    snap = Snapshot(st.state,sha256(json.dumps(signature).encode()).hexdigest(),st.opens,
                    108000-st.remaining,st.completed,st.ready and st.opens>0,
                    not (command & 4),refs==0 and st.ready)
    save(folder/(name+".json"),dict(status=asdict(st),identity=signature,command=command,
                                   refs=refs,snapshot=asdict(snap)))
    return snap


def start(folder, role, kit, sdk, mode):
    cmd = [sys.executable,"-IB","-c",WORKER,str(kit),sdk,str(folder/(role+".mp4")),mode]
    with (folder/(role+".stderr")).open("xb") as err:
        return subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                stderr=err,close_fds=True,bufsize=0)


def finish(child, folder, role, mode, before):
    try:
        raw,_=child.communicate(timeout=0.55 if role=="contender" else 100)
    except subprocess.TimeoutExpired as exc:
        # Never send a signal to a possibly active device owner on a timeout.
        # The release check must be reconciled separately before any new work.
        if child.stdin and not child.stdin.closed:
            child.stdin.close()
        (folder/(role+".incomplete")).write_bytes(exc.stdout or b"")
        save(folder/(role+".timeout.json"),dict(pid=child.pid,exit=child.poll(),held=True))
        raise
    code=child.returncode
    save(folder/(role+".exit.json"),dict(pid=child.pid,exit=code))
    (folder/(role+".stdout")).write_bytes(raw)
    if mode in OVERLAP:
        ack,sep,raw=raw.partition(b"\n")
        require(sep and ack==("ACK "+mode).encode(),"missing timely worker acknowledgment")
    output=folder/(role+".mp4")
    published=os.path.lexists(output)
    if mode=="abrupt":
        require(code==-9 and not raw and not published, "expected controlled process loss")
        result="signal"
    else:
        data=json.loads(raw)
        result=data.get("error","ok")
        if mode=="contender":
            require((code,result,published)==(3,"busy",False),"observed no Busy refusal")
        elif mode=="cancel":
            require((code,result,published)==(130,"interrupted",False),"cancel unresolved")
        else:
            require(code==0 and result=="ok" and published and not output.is_symlink() and
                    data["output"]==str(output) and data["frames"]==135 and
                    data["first_sequence"]==before.accepted and
                    data["next_sequence"]==before.accepted+135 and
                    data["mp4_sha256"]==MP4==digest(output),"camera evidence")
            frames=[json.loads(line) for line in (folder/"frames.jsonl").read_text().splitlines()]
            require(len(frames)==135,"frame count")
            last=0
            for i,frame in enumerate(frames):
                path=folder/f"frame-{i}.hevc"
                require(frame["sequence"]==before.accepted+i and frame["index"]==i and
                        frame["elapsed_ns"]>last and frame["bytes"]==path.stat().st_size>0 and
                        frame["sha256"]==digest(path),"camera frame receipt")
                last=frame["elapsed_ns"]
    return Process(child.pid,code,result,published)


def overlap(api, kit, sdk, folder, mode, owner, before, report):
    require(select.select([owner.stdout],[],[],55)[0],"first command timeout")
    marker=os.read(owner.stdout.fileno(),1)
    (folder/"barrier").write_bytes(marker)
    require(marker==b"!", "missing first command")
    start_time=monotonic()
    busy=snapshot(api,sdk,folder,"overlap")
    report["overlapping"]=asdict(busy)
    require(busy.session==before.session and busy.state=="busy" and
            busy.opens==before.opens+1 and busy.accepted==before.accepted+1 and
            busy.completed==before.completed, "invalid ownership barrier")
    contender=start(folder,"contender",kit,sdk,"contender")
    report["contender"]=asdict(finish(contender,folder,"contender","contender",before))
    require(snapshot(api,sdk,folder,"after-contender")==busy and
            owner.poll() is None and monotonic()-start_time<0.8,"missed overlap")
    owner.stdin.write((mode+"\n").encode())


def check_predecessor(prior):
    mode=prior["mode"]
    before,stopped=(Snapshot(**prior[k]) for k in ("before","stopped"))
    job=Process(**prior["owner"])
    delta=1 if mode in ("cancel","abrupt") else 135
    require(before.session==stopped.session and before.state=="ready" and
            before.master_disabled and before.owner_absent and before.accepted==before.completed and
            before.opens>=0 and before.accepted>=0 and job.pid>0 and
            stopped.opens==before.opens+1 and stopped.accepted==before.accepted+delta and
            stopped.accepted==stopped.completed and stopped.parked and
            stopped.master_disabled and stopped.owner_absent and stopped.state=="ready","prior ledger")
    if mode in OVERLAP:
        busy=Snapshot(**prior["overlapping"])
        check_overlap(mode,before,job,Process(**prior["contender"]),busy,stopped)
        require(busy.accepted==before.accepted+1 and busy.completed==before.completed,"prior overlap")
    else:
        require((job.exit_code,job.result,job.output_published)==(0,"ok",True),"prior outcome")


def admission(mode, before, prior):
    require(before.state=="ready" and before.accepted==before.completed and
            before.master_disabled and before.owner_absent and
            0 <= before.accepted < 108000-135, "initial admission")
    if mode=="first":
        require(prior is None and before.opens==before.accepted==0, "first use already consumed")
        return
    require(prior and prior["pass"] is True and Snapshot(**prior["stopped"])==before and
            before.parked and before.opens>0 and before.accepted>=135,"unverified previous job")
    require(prior["mode"] in (OVERLAP if mode=="successor" else ("first","successor")),
            "wrong predecessor")
    check_predecessor(prior)


def execute(api, kit, sdk, mode, folder, prior, report):
    before=snapshot(api,sdk,folder,"before")
    report["before"]=asdict(before)
    admission(mode,before,prior)
    st=api.status().check(135)
    require(st.expires-time()>180, "insufficient case and teardown window")
    owner=start(folder,"owner",kit,sdk,mode)
    errors={}
    try:
        if mode in OVERLAP:
            overlap(api,kit,sdk,folder,mode,owner,before,report)
    except BaseException as exc:
        errors["overlap"]=repr(exc)
    try:
        job=finish(owner,folder,"owner",mode,before)
        report["owner"]=asdict(job)
    except BaseException as exc:
        errors["owner"]=repr(exc)
    # A task still inside the device driver can hold the same mutex as
    # sysfs status. Write a failed receipt and defer observation to the
    # operator if either process has an unresolved wait.
    if owner.poll() is None or any(folder.glob("*.timeout.json")):
        errors["release"]="unverified after unresolved wait"
        report["errors"]=errors
        raise RuntimeError("preserve session for review",errors)
    try:
        stopped=snapshot(api,sdk,folder,"stopped")
        report["stopped"]=asdict(stopped)
    except BaseException as exc:
        errors["release"]=repr(exc)
    if errors:
        report["errors"]=errors
        raise RuntimeError("preserve session for review",errors)
    expected=before.accepted+(1 if mode in ("abrupt","cancel") else 135)
    require(stopped.session==before.session and stopped.state=="ready" and
            stopped.parked and stopped.owner_absent and stopped.master_disabled and
            stopped.completed==stopped.accepted==expected and
            stopped.opens==before.opens+1, "incomplete retirement")
    if prior:
        require(job.pid!=prior["owner"]["pid"],"distinct workers required")
    if mode=="successor":
        check_handoff(prior["mode"],Snapshot(**prior["before"]),Process(**prior["owner"]),
                      Process(**prior["contender"]),Snapshot(**prior["overlapping"]),
                      before,job,stopped)
    check_predecessor(report)
    report["pass"]=True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case",choices=CASES)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--kit",type=Path,required=True)
    parser.add_argument("--kit-sha256",required=True)
    parser.add_argument("--previous",type=Path,help="reviewed previous case receipt")
    parser.add_argument("--previous-sha256")
    args=parser.parse_args()
    os.umask(0o077)
    kit=args.kit.resolve(strict=True)
    require(os.geteuid()!=0 and sys.flags.isolated and kit.is_file() and
            digest(kit)==args.kit_sha256, "run unprivileged with -IB and verified kit")
    sys.path.insert(0,str(kit))
    import hawkeye as api
    require(api.paired(),"paired kit required")
    prior=None
    if args.previous:
        raw=args.previous.read_bytes()
        require(sha256(raw).hexdigest()==args.previous_sha256,"prior receipt changed")
        prior=json.loads(raw)
        required={"owner.exit.json","owner.stdout","before.json","stopped.json"}
        if prior["mode"] in OVERLAP:
            required.update({"overlap.json","after-contender.json","barrier",
                             "contender.exit.json","contender.stdout"})
        if prior["mode"] not in ("abrupt","cancel"):
            required.update({"owner.mp4","frames.jsonl"})
            required.update(f"frame-{i}.hevc" for i in range(135))
            require(prior["hashes"]["owner.mp4"]==MP4,"previous camera checksum")
        require(prior["kit"]==args.kit_sha256 and required <= prior["hashes"].keys(),
                "previous source or evidence")
        for name,h in prior["hashes"].items():
            p=args.previous.parent/name
            require(Path(name).name==name and not p.is_symlink() and p.is_file() and digest(p)==h,
                    "previous evidence changed")
        for name,key in (("before","before"),("stopped","stopped"),("overlap","overlapping"),
                         ("after-contender","overlapping")):
            if name+".json" in required:
                row=json.loads((args.previous.parent/(name+".json")).read_bytes())
                require(row["snapshot"]==prior[key],"previous observation mismatch")
        for name in ("owner","contender"):
            if name+".exit.json" in required:
                row=json.loads((args.previous.parent/(name+".exit.json")).read_bytes())
                require(row==dict(pid=prior[name]["pid"],exit=prior[name]["exit_code"]),"previous exit")
    folder=args.folder.resolve()
    folder.mkdir(mode=0o700)
    report={"mode":args.case,"pass":False,"previous":args.previous_sha256,"kit":args.kit_sha256}
    try:
        execute(api,kit,args.kit_sha256,args.case,folder,prior,report)
    except BaseException as exc:
        report["exception"]=repr(exc)
        report["pass"]=False
        raise
    finally:
        report["hashes"]={p.name:digest(p) for p in folder.iterdir() if p.is_file() and not p.is_symlink()}
        save(folder/"receipt.json",report)
    print("Case complete. Stop for independent review.",digest(folder/"receipt.json"))


if __name__=="__main__":
    main()
