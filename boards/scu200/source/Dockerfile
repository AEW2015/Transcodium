FROM ubuntu:22.04 AS vivado-compat
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libtinfo5 libncurses5

FROM ubuntu:24.04

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        bash build-essential ca-certificates cpio curl device-tree-compiler dosfstools \
        e2fsprogs ffmpeg file git iverilog libasound2t64 libfontconfig1 libfreetype6 libgl1 \
        libglib2.0-0t64 libgtk2.0-0t64 libgtk-3-0t64 libncurses6 libnss3 libsecret-1-0 \
        libtinfo6 libudev1 libusb-1.0-0 libx11-6 libxext6 libxi6 libxrender1 libxss1 \
        libxt6t64 libxtst6 locales lrzsz mtools openssh-client \
        picocom python3 python3-pexpect rsync shellcheck tcl u-boot-tools unzip usbutils \
        verilator xz-utils zstd \
    && locale-gen en_US.UTF-8 \
    && rm -rf /var/lib/apt/lists/*

# Vivado's Ubuntu runtime still needs the ncurses 5 ABI, which Noble no longer ships.
COPY --from=vivado-compat /lib/x86_64-linux-gnu/libtinfo.so.5* /usr/local/lib/
COPY --from=vivado-compat /lib/x86_64-linux-gnu/libncurses.so.5* /usr/local/lib/
RUN ldconfig

# The native GCC 9 shipped with Vivado's LPDDR generator uses non-multiarch paths.
RUN for header in bits sys gnu asm; do \
        ln -s "/usr/include/x86_64-linux-gnu/$header" "/usr/local/include/$header"; \
    done \
    && for file in crt1.o crti.o crtn.o Scrt1.o libc.so; do \
        ln -s "/usr/lib/x86_64-linux-gnu/$file" "/usr/lib/$file"; \
    done

COPY --chmod=755 entrypoint /usr/local/bin/fpga-entrypoint
COPY --chmod=755 check-vivado /usr/local/bin/check-vivado
COPY check-parts.tcl /usr/local/share/scu200/check-parts.tcl
ENV HOME=/tmp/fpga-home LANG=en_US.UTF-8 PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/fpga-entrypoint"]
CMD ["bash"]
