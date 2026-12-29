obj-m := cpav2.o
KDIR ?= /lib/modules/$(shell uname -r)/build
.PHONY: all
all:
	$(MAKE) -C "$(KDIR)" M="$(CURDIR)" modules
