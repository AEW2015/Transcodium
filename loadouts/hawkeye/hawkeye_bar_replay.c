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
    AV1_OUTPUT_CAPACITY = 65536, PCM1080_OUTPUT_CAPACITY = 0x4c0000,
    PCM1440_OUTPUT_CAPACITY = 0x800000, STANDARD_INPUT_CAPACITY = 0x800000,
    HEVC1440_INPUT_CAPACITY = 65536,
};

static const uint64_t second_bank = UINT64_C(0x40000000);
enum frame_layout {LAYOUT_AV1, LAYOUT_PCM1080, LAYOUT_PCM1440, LAYOUT_AV1_1440};

struct frame_window {
    uint64_t input_address;
    uint64_t output_address;
    uint32_t input_capacity;
    uint32_t output_capacity;
};

struct expected_frame {
    enum frame_layout layout;
    uint32_t persona;
    uint32_t bytes;
    bool keyframe;
};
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

static struct frame_window window_for(enum frame_layout layout, unsigned stream)
{
    static const uint32_t capacities[] = {
        [LAYOUT_AV1] = AV1_OUTPUT_CAPACITY,
        [LAYOUT_PCM1080] = PCM1080_OUTPUT_CAPACITY,
        [LAYOUT_PCM1440] = PCM1440_OUTPUT_CAPACITY,
        [LAYOUT_AV1_1440] = AV1_OUTPUT_CAPACITY,
    };
    bool stream_zero_only = layout == LAYOUT_PCM1440 || layout == LAYOUT_AV1_1440;
    require(stream <= 1 && (!stream_zero_only || stream == 0), "the selected layout requires stream 0");
    uint64_t base = stream ? second_bank : 0;
    uint64_t output_offset = layout == LAYOUT_PCM1440 ? UINT64_C(0x800000) : UINT64_C(0xb40000);
    uint32_t input_capacity = layout == LAYOUT_AV1_1440 ? HEVC1440_INPUT_CAPACITY : STANDARD_INPUT_CAPACITY;
    uint32_t output_capacity = capacities[layout];
    require(input_capacity <= output_offset && output_offset <= second_bank &&
            output_capacity <= second_bank - output_offset, "invalid HawkEye frame layout");
    return (struct frame_window){base, base + output_offset, input_capacity, output_capacity};
}

static bool fits_padded(uint64_t bytes, uint32_t capacity)
{
    return bytes > 0 && bytes <= capacity && ((bytes + 3) & ~UINT64_C(3)) <= capacity;
}

static bool is_pcm_persona(uint32_t persona)
{
    return (persona >= 3 && persona <= 4) || (persona >= 6 && persona <= 9);
}

static void pack_frame(uint32_t *words, unsigned stream, bool random_access,
                       uint32_t generation, uint32_t epoch, uint32_t sequence,
                       uint64_t pts, uint64_t dts, uint32_t length, struct frame_window window)
{
    require(fits_padded(length, window.input_capacity), "compressed picture exceeds the selected ingress window");
    set_bits(words, 1, 1, random_access);
    set_bits(words, 2, 64, dts);
    set_bits(words, 66, 64, pts);
    set_bits(words, 130, 32, window.output_capacity);
    set_bits(words, 162, 32, length);
    set_bits(words, 194, 64, window.output_address);
    set_bits(words, 258, 64, window.input_address);
    set_bits(words, 322, 32, stream + 10);
    set_bits(words, 354, 32, stream);
    set_bits(words, 386, 32, sequence);
    set_bits(words, 418, 32, epoch);
    set_bits(words, 450, 32, generation);
}

static uint32_t upload_picture(volatile uint32_t *bar, struct frame_window window, const char *input)
{
    FILE *source = fopen(input, "rb");
    require(source != NULL, "could not open compressed picture");
    struct stat info;
    require(fstat(fileno(source), &info) == 0 && S_ISREG(info.st_mode) && info.st_size > 0 &&
            fits_padded((uint64_t)info.st_size, window.input_capacity),
            "compressed input requires a regular file within the selected padded ingress window");
    uint32_t length = (uint32_t)info.st_size;
    set_memory_address(bar, window.input_address);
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

static void frame(volatile uint32_t *bar, char **arguments, const struct expected_frame *expected)
{
    unsigned stream = (unsigned)value(arguments[0], 1);
    uint32_t sequence = (uint32_t)value(arguments[1], UINT32_MAX);
    uint64_t pts = value(arguments[2], UINT64_MAX);
    uint64_t dts = value(arguments[3], UINT64_MAX);
    bool random_access = value(arguments[4], 1);
    uint32_t generation = transfer(bar, false, CSR_GENERATION, 0);
    uint32_t persona = transfer(bar, false, CSR_PERSONA, 0);
    if (expected)
        require(persona == expected->persona, "running persona does not match the geometry-specific fixture");
    else
        require((persona >= 1 && persona <= 9) || persona == 12,
                "select frame-av1-1440p for persona 10 or verify the running persona");
    enum frame_layout layout = expected ? expected->layout : (is_pcm_persona(persona) ? LAYOUT_PCM1080 : LAYOUT_AV1);
    struct frame_window window = window_for(layout, stream);
    uint32_t epoch = transfer(bar, false, CSR_EPOCH_A + stream, 0);
    uint32_t stream_state = transfer(bar, false, CSR_STREAM_STATE, 0);
    require(stream_state & (UINT32_C(1) << (8 + stream)), "selected input window is busy or uncalibrated");
    FILE *capture = new_capture(arguments[6]);
    uint64_t upload_started = now_ns();
    uint32_t length = upload_picture(bar, window, arguments[5]);
    uint32_t desc[DESCRIPTOR_WORDS] = {0};
    pack_frame(desc, stream, random_access, generation, epoch, sequence, pts, dts, length, window);
    for (unsigned word = 0; word < DESCRIPTOR_WORDS; word++)
        transfer(bar, true, 0x20 + stream * 16 + word, desc[word]);

    uint64_t submit_started = now_ns();
    transfer(bar, true, CSR_SUBMIT + stream, 1);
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
    if (!fits_padded(encoded, window.output_capacity) ||
        (expected && (encoded != expected->bytes || get_bits(completion, 0, 1) != expected->keyframe))) {
        if (encoded != 0)
            transfer(bar, true, CSR_RELEASE + stream, 1);
        require(false, "fenced output length or keyframe flag differs from the selected window or fixture");
    }
    uint64_t download_started = now_ns();
    download_picture(bar, window.output_address, encoded, capture);
    transfer(bar, true, CSR_RELEASE + stream, 1);
    printf("stream=%u sequence=%" PRIu32 " generation=%" PRIu32 " bytes=%" PRIu32
           " keyframe=%" PRIu64 " upload_and_stage_ns=%" PRIu64
           " submit_to_fenced_status_ns=%" PRIu64 " fetch_and_release_ns=%" PRIu64 "\n",
           stream, sequence, generation, encoded, get_bits(completion, 0, 1),
           submit_started - upload_started, completed - submit_started, now_ns() - download_started);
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
    bool geometry_layout = argc >= 2 && !strcmp(argv[1], "layout-av1-1440p");
    if ((geometry_layout && (argc == 2 || argc == 3)) ||
        (argc == 2 && (!strcmp(argv[1], "layout") || !strcmp(argv[1], "layout-pcm") ||
                       !strcmp(argv[1], "layout-pcm1440")))) {
        uint32_t words[DESCRIPTOR_WORDS] = {0};
        enum frame_layout layout = geometry_layout ? LAYOUT_AV1_1440 :
            (!strcmp(argv[1], "layout") ? LAYOUT_AV1 : (!strcmp(argv[1], "layout-pcm") ? LAYOUT_PCM1080 : LAYOUT_PCM1440));
        unsigned stream = layout == LAYOUT_PCM1440 || geometry_layout ? 0 : 1;
        uint32_t length = argc == 3 ? (uint32_t)value(argv[2], HEVC1440_INPUT_CAPACITY) : 40;
        pack_frame(words, stream, true, 1, 0, 2, 9000, 8995, length, window_for(layout, stream));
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
    if (argc == 13 && !strcmp(argv[2], "frame-pcm1440")) {
        (void)value(argv[3], 0);
        struct expected_frame expected = {
            .layout = LAYOUT_PCM1440,
            .persona = (uint32_t)value(argv[10], UINT32_MAX),
            .bytes = (uint32_t)value(argv[11], PCM1440_OUTPUT_CAPACITY),
            .keyframe = value(argv[12], 1),
        };
        require(is_pcm_persona(expected.persona) && expected.bytes != 0,
                "invalid pcm1440 persona or expected length");
        frame(open_bar(argv[1]), argv + 3, &expected);
        return 0;
    }
    if (argc == 12 && !strcmp(argv[2], "frame-av1-1440p")) {
        (void)value(argv[3], 0);
        struct expected_frame expected = {
            .layout = LAYOUT_AV1_1440,
            .persona = 10,
            .bytes = (uint32_t)value(argv[10], AV1_OUTPUT_CAPACITY),
            .keyframe = value(argv[11], 1),
        };
        require(fits_padded(expected.bytes, AV1_OUTPUT_CAPACITY), "invalid persona 10 expected length");
        frame(open_bar(argv[1]), argv + 3, &expected);
        return 0;
    }
    if (argc == 6 && !strcmp(argv[2], "load-verified")) {
        load_verified(open_bar(argv[1]), argv[3], argv[4], argv[5]);
        return 0;
    }
    fprintf(stderr, "usage: %s RESOURCE0 info\n"
                    "       %s RESOURCE0 frame STREAM SEQUENCE PTS DTS RANDOM_ACCESS INPUT OUTPUT\n"
                    "       %s RESOURCE0 frame-pcm1440 0 SEQUENCE PTS DTS RANDOM_ACCESS INPUT OUTPUT PERSONA BYTES KEYFRAME\n"
                    "       %s RESOURCE0 frame-av1-1440p 0 SEQUENCE PTS DTS RANDOM_ACCESS INPUT OUTPUT BYTES KEYFRAME\n"
                    "       %s layout-av1-1440p [INPUT_BYTES]\n",
            argv[0], argv[0], argv[0], argv[0], argv[0]);
    return 2;
}
