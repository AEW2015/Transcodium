// SPDX-License-Identifier: MIT
// Linux host for the HawkEye BAR0 mailbox. Use a mapped PCI resource0 file.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error The BAR and descriptor protocol requires a little-endian host
#endif

enum {
    BAR_SIZE = 4096, BAR_NATIVE_ID = 0x000, BAR_MAILBOX_ID = 0x800,
    BAR_ARGUMENT = 0x808, BAR_COMMAND = 0x810, BAR_STATUS = 0x818,
    BAR_RESULT = 0x820, BAR_ACK = 0x828,
    MAILBOX_READY = 1, MAILBOX_REPLY = 2, MAILBOX_ERROR = 4, MAILBOX_OVERRUN = 8,
    CSR_ID = 0x00, CSR_GENERATION = 0x01, CSR_PERSONA = 0x02,
    CSR_CONTROL = 0x03, CSR_BASE_ID = 0x10, CSR_PR_VERSION = 0x18,
    CSR_PR_PERSONA = 0x19, CSR_PR_REQUEST = 0x1a, CSR_PR_WORD = 0x1b,
    CSR_PR_LAST_WORD = 0x1c, CSR_PR_IMAGE_STATE = 0x1d, CSR_PR_IMAGE_PERSONA = 0x1e,
    CSR_PR_SOURCE_ERROR = 0x1f, CSR_SUBMIT = 0x60, CSR_POP = 0x62,
    CSR_RELEASE = 0x64, CSR_STREAM_STATE = 0x68, CSR_EPOCH_A = 0x69,
    CSR_MEM_LOW = 0x70, CSR_MEM_HIGH = 0x71, CSR_MEM_DATA = 0x72,
    DESCRIPTOR_WORDS = 16, COMPLETION_WORDS = 10,
    AV1_OUTPUT_CAPACITY = 65536, PCM_OUTPUT_CAPACITY = 0x4c0000,
};

static const uint64_t second_bank = UINT64_C(0x40000000);
static const uint64_t output_offset = UINT64_C(0xb40000);
static const uint64_t input_capacity = UINT64_C(0x800000);
static const uint64_t poll_timeout_ns = UINT64_C(2000000000);

static void require(bool valid, const char *message)
{
    if (!valid) {
        fprintf(stderr, "%s\n", message);
        exit(EXIT_FAILURE);
    }
}

static uint64_t now_ns(void)
{
    struct timespec time;
    require(clock_gettime(CLOCK_MONOTONIC, &time) == 0, "clock_gettime failed");
    return (uint64_t)time.tv_sec * UINT64_C(1000000000) + (uint64_t)time.tv_nsec;
}

static uint64_t value(const char *text, uint64_t maximum)
{
    char *end = NULL;
    errno = 0;
    uint64_t number = strtoull(text, &end, 0);
    require(*text && *text != '-' && !errno && end && !*end && number <= maximum, "invalid numeric argument");
    return number;
}

static uint32_t read_bar(volatile uint32_t *bar, unsigned offset)
{
    return bar[offset / sizeof(uint32_t)];
}

static void write_bar(volatile uint32_t *bar, unsigned offset, uint32_t data)
{
    bar[offset / sizeof(uint32_t)] = data;
}

static uint32_t wait_bar(volatile uint32_t *bar, uint32_t flag)
{
    uint64_t start = now_ns();
    for (;;) {
        uint32_t status = read_bar(bar, BAR_STATUS);
        require(!(status & MAILBOX_OVERRUN), "BAR mailbox command overrun");
        if (status & flag)
            return status;
        require(now_ns() - start < poll_timeout_ns, "BAR mailbox timeout");
    }
}

static uint32_t transfer(volatile uint32_t *bar, bool write, unsigned reg, uint32_t data)
{
    uint32_t status = wait_bar(bar, MAILBOX_READY);
    require(!(status & MAILBOX_REPLY), "BAR mailbox has an outstanding reply");
    if (write)
        write_bar(bar, BAR_ARGUMENT, data);
    atomic_thread_fence(memory_order_seq_cst);
    write_bar(bar, BAR_COMMAND, reg | (write ? UINT32_C(0x80000000) : 0));
    status = wait_bar(bar, MAILBOX_REPLY);
    uint32_t result = read_bar(bar, BAR_RESULT);
    write_bar(bar, BAR_ACK, 1);
    if (status & MAILBOX_ERROR) {
        fprintf(stderr, "HawkEye control register 0x%02x rejected the %s\n", reg, write ? "write" : "read");
        exit(EXIT_FAILURE);
    }
    return result;
}

static volatile uint32_t *open_bar(const char *path)
{
    int fd = open(path, O_RDWR | O_SYNC);
    require(fd >= 0, "could not open the PCI resource0 path");
    struct stat info;
    require(fstat(fd, &info) == 0 && info.st_size >= BAR_SIZE, "BAR0 is smaller than 4096 bytes");
    void *mapping = mmap(NULL, BAR_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    require(mapping != MAP_FAILED, "could not map PCI BAR0");
    close(fd);
    volatile uint32_t *bar = mapping;
    require(read_bar(bar, BAR_NATIVE_ID) == UINT32_C(0x48454e44) &&
            read_bar(bar, BAR_MAILBOX_ID) == UINT32_C(0x48434d31), "wrong HawkEye BAR image or missing mailbox");
    require(transfer(bar, false, CSR_ID, 0) == UINT32_C(0x48534331), "wrong HawkEye control version");
    return bar;
}

static void set_memory_address(volatile uint32_t *bar, uint64_t address)
{
    transfer(bar, true, CSR_MEM_LOW, (uint32_t)address);
    transfer(bar, true, CSR_MEM_HIGH, (uint32_t)(address >> 32));
}

static void set_bits(uint32_t *words, unsigned start, unsigned width, uint64_t field)
{
    for (unsigned bit = 0; bit < width; bit++) {
        unsigned position = start + bit;
        if ((field >> bit) & 1)
            words[position / 32] |= UINT32_C(1) << (position % 32);
    }
}

static uint64_t get_bits(const uint32_t *words, unsigned start, unsigned width)
{
    uint64_t result = 0;
    for (unsigned bit = 0; bit < width; bit++) {
        unsigned position = start + bit;
        result |= (uint64_t)((words[position / 32] >> (position % 32)) & 1) << bit;
    }
    return result;
}

static void pack_frame(uint32_t *words, unsigned stream, bool random_access,
                       uint32_t generation, uint32_t epoch, uint32_t sequence,
                       uint64_t pts, uint64_t dts, uint32_t length, uint32_t output_capacity)
{
    uint64_t base = stream ? second_bank : 0;
    set_bits(words, 1, 1, random_access);
    set_bits(words, 2, 64, dts);
    set_bits(words, 66, 64, pts);
    set_bits(words, 130, 32, output_capacity);
    set_bits(words, 162, 32, length);
    set_bits(words, 194, 64, base + output_offset);
    set_bits(words, 258, 64, base);
    set_bits(words, 322, 32, stream + 10);
    set_bits(words, 354, 32, stream);
    set_bits(words, 386, 32, sequence);
    set_bits(words, 418, 32, epoch);
    set_bits(words, 450, 32, generation);
}

static uint32_t upload_picture(volatile uint32_t *bar, uint64_t base, const char *input)
{
    FILE *source = fopen(input, "rb");
    require(source != NULL, "could not open compressed picture");
    struct stat info;
    require(fstat(fileno(source), &info) == 0 && S_ISREG(info.st_mode) && info.st_size > 0 &&
            (uint64_t)info.st_size <= input_capacity, "compressed input requires a regular file of at most 8 MiB");
    uint32_t length = (uint32_t)info.st_size;
    set_memory_address(bar, base);
    for (uint32_t offset = 0; offset < length; offset += 4) {
        uint32_t word = 0;
        uint32_t wanted = length - offset < 4 ? length - offset : 4;
        require(fread(&word, 1, wanted, source) == wanted, "could not read complete compressed picture");
        transfer(bar, true, CSR_MEM_DATA, word);
    }
    require(fclose(source) == 0, "could not close compressed picture");
    return length;
}

static FILE *new_capture(const char *output)
{
    int fd = open(output, O_WRONLY | O_CREAT | O_EXCL, 0644);
    require(fd >= 0, "could not create a new output file");
    FILE *capture = fdopen(fd, "wb");
    require(capture != NULL, "could not open output stream");
    return capture;
}

static void download_picture(volatile uint32_t *bar, uint64_t address, uint32_t length, FILE *capture)
{
    set_memory_address(bar, address);
    for (uint32_t offset = 0; offset < length; offset += 4) {
        uint32_t word = transfer(bar, false, CSR_MEM_DATA, 0);
        uint32_t wanted = length - offset < 4 ? length - offset : 4;
        require(fwrite(&word, 1, wanted, capture) == wanted, "could not write complete encoded picture");
    }
    require(fclose(capture) == 0, "could not flush encoded picture");
}

struct paced_expected {
    uint32_t bytes;
    bool keyframe;
};

static void require_paced_identity(volatile uint32_t *bar)
{
    require(transfer(bar, false, CSR_GENERATION, 0) == 1 &&
            transfer(bar, false, CSR_PERSONA, 0) == 11,
            "paced BAR replay requires cold-boot native UHD HEVC to AV1 persona 11");
}

static void drain_paced(volatile uint32_t *bar)
{
    require_paced_identity(bar);
    const uint32_t debt = UINT32_C(0x054);  // stream 0 command, completion and output lease
    const uint32_t ready = UINT32_C(0x101); // stream 0 command ready and input available
    const uint64_t begin = now_ns();
    uint32_t state;
    do {
        state = transfer(bar, false, CSR_STREAM_STATE, 0);
        require(now_ns() - begin < poll_timeout_ns, "paced BAR replay did not drain");
    } while ((state & (debt | ready)) != ready);
    printf("generation=1 persona=11 stream_state=%" PRIu32 " drained_ns=%" PRIu64 "\n", state, now_ns());
}

static void frame(volatile uint32_t *bar, char **arguments, const struct paced_expected *paced)
{
    unsigned stream = (unsigned)value(arguments[0], 1);
    uint32_t sequence = (uint32_t)value(arguments[1], UINT32_MAX);
    uint64_t pts = value(arguments[2], UINT64_MAX);
    uint64_t dts = value(arguments[3], UINT64_MAX);
    bool random_access = value(arguments[4], 1);
    uint64_t base = stream ? second_bank : 0;
    uint32_t generation = transfer(bar, false, CSR_GENERATION, 0);
    uint32_t persona = transfer(bar, false, CSR_PERSONA, 0);
    require(persona >= 1 && persona <= 12, "unrecognized HawkEye codec persona");
    if (paced)
        require(stream == 0 && generation == 1 && persona == 11 && pts == sequence && dts == sequence,
                "paced frame does not match stream 0 and the cold-boot HEVC to AV1 profile");
    uint32_t output_capacity = (persona <= 2 || persona == 5 || persona == 10 || persona == 11 || persona == 12) ? AV1_OUTPUT_CAPACITY : PCM_OUTPUT_CAPACITY;
    uint32_t epoch = transfer(bar, false, CSR_EPOCH_A + stream, 0);
    uint32_t stream_state = transfer(bar, false, CSR_STREAM_STATE, 0);
    require(stream_state & (UINT32_C(1) << (8 + stream)), "selected input window is busy or uncalibrated");
    FILE *capture = new_capture(arguments[6]);
    uint64_t upload_started = now_ns();
    uint32_t length = upload_picture(bar, base, arguments[5]);
    const uint64_t uploaded = paced ? now_ns() : 0;
    uint32_t desc[DESCRIPTOR_WORDS] = {0};
    pack_frame(desc, stream, random_access, generation, epoch, sequence, pts, dts, length, output_capacity);
    for (unsigned word = 0; word < DESCRIPTOR_WORDS; word++)
        transfer(bar, true, 0x20 + stream * 16 + word, desc[word]);

    uint64_t submit_started = now_ns();
    transfer(bar, true, CSR_SUBMIT + stream, 1);
    const uint64_t submitted = paced ? now_ns() : 0;
    do {
        stream_state = transfer(bar, false, CSR_STREAM_STATE, 0);
        require(now_ns() - submit_started < poll_timeout_ns, "timed out waiting for a fenced completion");
    } while (!(stream_state & (UINT32_C(1) << (4 + stream))));
    uint64_t completed = now_ns();

    uint32_t completion[COMPLETION_WORDS];
    for (unsigned word = 0; word < COMPLETION_WORDS; word++)
        completion[word] = transfer(bar, false, 0x40 + stream * 16 + word, 0);
    require(get_bits(completion, 201, 32) == sequence && get_bits(completion, 233, 32) == epoch &&
            get_bits(completion, 265, 32) == generation && get_bits(completion, 73, 64) == pts &&
            get_bits(completion, 9, 64) == dts && get_bits(completion, 169, 32) == stream + 10,
            "completion tag or timestamps mismatch");
    unsigned status = (unsigned)get_bits(completion, 1, 8);
    transfer(bar, true, CSR_POP + stream, 1);
    if (status != 0) {
        fprintf(stderr, "HawkEye frame completed with status 0x%02x\n", status);
        exit(EXIT_FAILURE);
    }
    uint32_t encoded = (uint32_t)get_bits(completion, 137, 32);
    if (paced && (encoded != paced->bytes || get_bits(completion, 0, 1) != paced->keyframe)) {
        transfer(bar, true, CSR_RELEASE + stream, 1);
        require(false, "paced fenced size or keyframe differs from the approved oracle");
    }
    require(encoded > 0 && encoded <= output_capacity, "invalid encoded output size");
    uint64_t download_started = now_ns();
    download_picture(bar, base + output_offset, encoded, capture);
    const uint64_t fetched = paced ? now_ns() : 0;
    transfer(bar, true, CSR_RELEASE + stream, 1);
    const uint64_t host_complete = now_ns();
    printf("stream=%u sequence=%" PRIu32 " generation=%" PRIu32 " bytes=%" PRIu32
           " keyframe=%" PRIu64 " upload_and_stage_ns=%" PRIu64
           " submit_to_fenced_status_ns=%" PRIu64 " fetch_and_release_ns=%" PRIu64,
           stream, sequence, generation, encoded, get_bits(completion, 0, 1),
           submit_started - upload_started, completed - submit_started, host_complete - download_started);
    if (paced)
        printf(" upload_started_ns=%" PRIu64 " uploaded_ns=%" PRIu64 " submit_started_ns=%" PRIu64
               " submitted_ns=%" PRIu64 " fenced_ns=%" PRIu64 " fetch_started_ns=%" PRIu64
               " fetched_ns=%" PRIu64 " host_complete_ns=%" PRIu64,
               upload_started, uploaded, submit_started, submitted, completed, download_started,
               fetched, host_complete);
    putchar('\n');
}

static void load_verified(volatile uint32_t *bar, const char *base_id, const char *version, const char *persona)
{
    struct stat input;
    require(fstat(STDIN_FILENO, &input) == 0 && S_ISREG(input.st_mode) && input.st_size > 0,
            "run the manifest verifier to supply a verified image descriptor on standard input");
    int seals = fcntl(STDIN_FILENO, F_GET_SEALS);
    int required = F_SEAL_WRITE | F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_SEAL;
    require(seals >= 0 && (seals & required) == required, "verified image descriptor is not sealed");
    uint64_t bytes = (uint64_t)input.st_size;
    require(strlen(base_id) == 64 && strspn(base_id, "0123456789abcdef") == 64, "invalid base build ID");
    uint32_t interface = (uint32_t)value(version, UINT32_MAX);
    uint32_t expected_persona = (uint32_t)value(persona, UINT32_MAX);
    require(interface != 0 && expected_persona != 0, "invalid persona interface or identity");

    uint32_t original_generation = transfer(bar, false, CSR_GENERATION, 0);
    uint32_t control = transfer(bar, false, CSR_CONTROL, 0);
    require(control & (UINT32_C(1) << 7), "static controller is busy");
    for (unsigned word = 0; word < 8; word++) {
        char digits[9] = {0};
        memcpy(digits, base_id + 8 * (7 - word), 8);
        transfer(bar, true, CSR_BASE_ID + word, (uint32_t)strtoul(digits, NULL, 16));
    }
    transfer(bar, true, CSR_PR_VERSION, interface);
    transfer(bar, true, CSR_PR_PERSONA, expected_persona);
    uint64_t begin = now_ns();
    transfer(bar, true, CSR_PR_REQUEST, 3);
    for (;;) {
        if (transfer(bar, false, CSR_PR_IMAGE_STATE, 0) & 1)
            break;
        control = transfer(bar, false, CSR_CONTROL, 0);
        require((control & 0x70) == 0, "static controller rejected the image or failed to quiesce");
        require(now_ns() - begin < poll_timeout_ns, "timed out waiting for the isolated image reader");
    }
    require(transfer(bar, false, CSR_PR_IMAGE_PERSONA, 0) == expected_persona, "image reader selected a different persona");

    for (uint64_t offset = 0; offset < bytes; offset += 4) {
        uint64_t ready_start = now_ns();
        for (;;) {
            uint32_t image_state = transfer(bar, false, CSR_PR_IMAGE_STATE, 0);
            require(image_state & 1, "PR image reader stopped before accepting all image words");
            if (!(image_state & 2))
                break;
            require(now_ns() - ready_start < poll_timeout_ns, "PR image reader stopped taking data");
        }
        uint32_t word = 0;
        unsigned wanted = bytes - offset < 4 ? (unsigned)(bytes - offset) : 4;
        if (fread(&word, 1, wanted, stdin) != wanted) {
            transfer(bar, true, CSR_PR_SOURCE_ERROR, 1);
            require(false, "could not read complete verified image");
        }
        transfer(bar, true, offset + wanted == bytes ? CSR_PR_LAST_WORD : CSR_PR_WORD, word);
    }

    uint64_t completion_start = now_ns();
    do {
        control = transfer(bar, false, CSR_CONTROL, 0);
        require(now_ns() - completion_start < poll_timeout_ns, "timed out waiting for PR status and persona identity");
    } while ((control & 0x70) == 0);
    require((control & 0x17f) == 0x12, "PR failed or the new persona did not leave isolation");
    uint32_t generation = transfer(bar, false, CSR_GENERATION, 0);
    uint32_t running = transfer(bar, false, CSR_PERSONA, 0);
    require(generation == original_generation + 1 && running == expected_persona, "post-load identity or generation mismatch");
    printf("persona=%" PRIu32 " generation=%" PRIu32 " image_bytes=%" PRIu64
           " swap_to_verified_identity_ns=%" PRIu64 "\n", running, generation, bytes, now_ns() - begin);
}

int main(int argc, char **argv)
{
    if (argc == 2 && (!strcmp(argv[1], "layout") || !strcmp(argv[1], "layout-pcm"))) {
        uint32_t words[DESCRIPTOR_WORDS] = {0};
        uint32_t capacity = !strcmp(argv[1], "layout") ? AV1_OUTPUT_CAPACITY : PCM_OUTPUT_CAPACITY;
        pack_frame(words, 1, true, 1, 0, 2, 9000, 8995, 40, capacity);
        for (unsigned i = 0; i < DESCRIPTOR_WORDS; i++)
            printf("%08" PRIx32 "\n", words[i]);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[2], "info")) {
        volatile uint32_t *bar = open_bar(argv[1]);
        uint32_t generation = transfer(bar, false, CSR_GENERATION, 0);
        uint32_t persona = transfer(bar, false, CSR_PERSONA, 0);
        uint32_t status = transfer(bar, false, CSR_CONTROL, 0);
        printf("generation=%" PRIu32 " persona=%" PRIu32 " control=0x%08" PRIx32 "\n", generation, persona, status);
        return 0;
    }
    if (argc == 10 && !strcmp(argv[2], "frame")) {
        frame(open_bar(argv[1]), argv + 3, NULL);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[2], "drain-paced")) {
        drain_paced(open_bar(argv[1]));
        return 0;
    }
    if (argc == 9 && !strcmp(argv[2], "frame-paced")) {
        (void)value(argv[3], 119);
        (void)value(argv[4], 1);
        const struct paced_expected paced = {
            .bytes = (uint32_t)value(argv[7], AV1_OUTPUT_CAPACITY),
            .keyframe = value(argv[8], 1),
        };
        require(paced.bytes != 0, "paced output length must be nonzero");
        char *fixed[] = {"0", argv[3], argv[3], argv[3], argv[4], argv[5], argv[6]};
        frame(open_bar(argv[1]), fixed, &paced);
        return 0;
    }
    if (argc == 6 && !strcmp(argv[2], "load-verified")) {
        load_verified(open_bar(argv[1]), argv[3], argv[4], argv[5]);
        return 0;
    }
    fprintf(stderr, "usage: %s RESOURCE0 info\n"
                    "       %s RESOURCE0 frame STREAM SEQUENCE PTS DTS RANDOM_ACCESS INPUT OUTPUT\n"
                    "       %s RESOURCE0 frame-paced SEQUENCE RANDOM_ACCESS INPUT OUTPUT BYTES KEYFRAME\n"
                    "       %s RESOURCE0 drain-paced\n", argv[0], argv[0], argv[0], argv[0]);
    return 2;
}
