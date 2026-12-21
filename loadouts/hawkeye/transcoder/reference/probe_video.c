/* Inspect one video stream using libavformat when ffprobe is unavailable. */
#include <inttypes.h>
#include <stdio.h>

#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/pixdesc.h>

static const char *name_or_unknown(const char *name)
{
    return name ? name : "unknown";
}

static void print_timestamp(int64_t timestamp)
{
    if (timestamp == AV_NOPTS_VALUE)
        printf("null");
    else
        printf("%" PRId64, timestamp);
}

int main(int argc, char **argv)
{
    AVFormatContext *format = NULL;
    AVPacket *packet = NULL;
    int status = 1;

    if (argc != 2) {
        fprintf(stderr, "Usage: %s <video file>\n", argv[0]);
        return 2;
    }
    if (avformat_open_input(&format, argv[1], NULL, NULL) < 0 ||
        avformat_find_stream_info(format, NULL) < 0) {
        fprintf(stderr, "Could not inspect %s\n", argv[1]);
        goto cleanup;
    }
    int index = av_find_best_stream(format, AVMEDIA_TYPE_VIDEO, -1, -1, NULL, 0);
    if (index < 0 || !(packet = av_packet_alloc()))
        goto cleanup;

    const AVStream *stream = format->streams[index];
    const AVCodecParameters *video = stream->codecpar;
    printf("{\"streams\":[{\"codec_name\":\"%s\",\"profile\":\"%s\",\"level\":%d,"
           "\"width\":%d,\"height\":%d,\"pix_fmt\":\"%s\",\"time_base\":\"%d/%d\","
           "\"color_range\":\"%s\",\"color_space\":\"%s\",\"color_transfer\":\"%s\","
           "\"color_primaries\":\"%s\",\"chroma_location\":\"%s\"}],\"packets\":[",
           avcodec_get_name(video->codec_id),
           name_or_unknown(avcodec_profile_name(video->codec_id, video->profile)),
           video->level, video->width, video->height, name_or_unknown(av_get_pix_fmt_name(video->format)),
           stream->time_base.num, stream->time_base.den,
           name_or_unknown(av_color_range_name(video->color_range)),
           name_or_unknown(av_color_space_name(video->color_space)),
           name_or_unknown(av_color_transfer_name(video->color_trc)),
           name_or_unknown(av_color_primaries_name(video->color_primaries)),
           name_or_unknown(av_chroma_location_name(video->chroma_location)));

    const char *separator = "";
    int read_status;
    while ((read_status = av_read_frame(format, packet)) >= 0) {
        if (packet->stream_index == index) {
            printf("%s{\"pts\":", separator);
            print_timestamp(packet->pts);
            printf(",\"dts\":");
            print_timestamp(packet->dts);
            printf(",\"duration\":%" PRId64 ",\"size\":%d,\"flags\":\"%s\"}",
                   packet->duration, packet->size, (packet->flags & AV_PKT_FLAG_KEY) ? "K" : "");
            separator = ",";
        }
        av_packet_unref(packet);
    }
    printf("]}\n");
    status = read_status != AVERROR_EOF;

cleanup:
    av_packet_free(&packet);
    avformat_close_input(&format);
    return status;
}
