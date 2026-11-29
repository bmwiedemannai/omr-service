VERSION := $(shell python3 -c 'import sys; sys.path.insert(0, "."); from omrpipe import VERSION; print(VERSION)')
DESTDIR ?=
PREFIX ?= /usr
SYSCONFDIR ?= /etc
UNITDIR ?= $(PREFIX)/lib/systemd/system
USERUNITDIR ?= $(PREFIX)/lib/systemd/user
SYSUSERSDIR ?= $(PREFIX)/lib/sysusers.d
FIREWALLDDIR ?= $(PREFIX)/lib/firewalld/services
SHAREDIR := $(PREFIX)/share/omr-service
# this project's branch of homr, which the package brings along as source
HOMR_SRC ?= ../homr-omr-service
HOMR_REV := $(shell git -C $(HOMR_SRC) rev-parse --short=10 HEAD 2>/dev/null)
LIBDIR := $(PREFIX)/lib/omr-service
DOCDIR ?= $(PREFIX)/share/doc/packages/omr-service

FILES := Makefile README.md DESIGN.md LICENSE omr-service.spec bin omrsvc/*.py omrsvc/static \
         omrpipe/*.py omrpipe/*.json dist tests/*.py bench/*.py bench/*.json bench/truth

# The score view in the browser needs the Verovio toolkit (LGPL-3.0): one file with its
# WebAssembly inside. It is not in git; `make verovio` fetches this version with npm
# and checks it against its hash.
VEROVIO_VERSION := 6.4.1
VEROVIO_SHA256 := 682b0917fa3b1a4977ed69cc19615816c21a95a71334be261e64d0aa5fa8a584
VENDOR := omrsvc/static/vendor

.PHONY: all install check dist verovio obs

all:

# The launchers find their packages next to themselves (through the symlinks in bin/).
install:
	install -d $(DESTDIR)$(LIBDIR)/bin $(DESTDIR)$(LIBDIR)/omrsvc/static $(DESTDIR)$(LIBDIR)/omrpipe \
	    $(DESTDIR)$(PREFIX)/bin
	install -m 644 omrsvc/*.py $(DESTDIR)$(LIBDIR)/omrsvc/
	install -m 644 omrsvc/static/*.* $(DESTDIR)$(LIBDIR)/omrsvc/static/
	if [ -d $(VENDOR) ]; then install -d $(DESTDIR)$(LIBDIR)/omrsvc/static/vendor && \
	    install -m 644 $(VENDOR)/* $(DESTDIR)$(LIBDIR)/omrsvc/static/vendor/; fi
	install -m 644 omrpipe/*.py omrpipe/*.json $(DESTDIR)$(LIBDIR)/omrpipe/
	install -m 755 bin/omr-service bin/omrpipe $(DESTDIR)$(LIBDIR)/bin/
	ln -sf ../lib/omr-service/bin/omr-service $(DESTDIR)$(PREFIX)/bin/omr-service
	ln -sf ../lib/omr-service/bin/omrpipe $(DESTDIR)$(PREFIX)/bin/omrpipe
	install -D -m 644 dist/omr-service.user.service $(DESTDIR)$(USERUNITDIR)/omr-service.service
	install -D -m 644 dist/omr-service.service $(DESTDIR)$(UNITDIR)/omr-service.service
	install -D -m 644 dist/omr-service.sysusers $(DESTDIR)$(SYSUSERSDIR)/omr-service.conf
	install -D -m 644 dist/omr-service-firewalld.xml $(DESTDIR)$(FIREWALLDDIR)/omr-service.xml
	install -D -m 640 dist/omr-service.conf $(DESTDIR)$(SYSCONFDIR)/omr-service/omr-service.conf
	install -D -m 755 dist/omr-service-setup $(DESTDIR)$(PREFIX)/bin/omr-service-setup
	install -D -m 644 dist/homr-requirements.txt $(DESTDIR)$(SHAREDIR)/homr-requirements.txt
	if [ -d engines/homr ]; then cp -a engines/homr $(DESTDIR)$(SHAREDIR)/homr; fi
	install -D -m 644 dist/omr-service.conf.example $(DESTDIR)$(DOCDIR)/omr-service.conf.example
	install -D -m 644 dist/farm/homr-svc.conf $(DESTDIR)$(DOCDIR)/farm/homr-svc.conf

verovio:
	tmp=$$(mktemp -d) && npm install --prefix $$tmp --no-audit --no-fund --ignore-scripts \
	    verovio@$(VEROVIO_VERSION) && \
	    echo "$(VEROVIO_SHA256)  $$tmp/node_modules/verovio/dist/verovio-toolkit-wasm.js" | sha256sum -c - && \
	    install -D -m 644 $$tmp/node_modules/verovio/dist/verovio-toolkit-wasm.js \
	        $(VENDOR)/verovio-toolkit-wasm.js && \
	    printf 'verovio %s, LGPL-3.0-only, https://www.verovio.org, from the npm package\n' \
	        $(VEROVIO_VERSION) > $(VENDOR)/verovio.txt

# Put the sources of both packages into a checkout of the OBS project (osc co PROJECT;
# osc mkpac omr-service omr-service-container the first time). Nothing is sent: look at
# `osc status` there, write the .changes entry and `osc commit` yourself.
OBS ?= $(HOME)/osc/home:bmwiedemannai:music
obs: dist
	test -d $(OBS)/omr-service -a -d $(OBS)/omr-service-container
	rm -f $(OBS)/omr-service/omr-service-*.tar.gz $(OBS)/omr-service/homr-*.tar.gz
	cp omr-service-$(VERSION).tar.gz homr-$(HOMR_REV).tar.gz omr-service.spec $(OBS)/omr-service/
	cp dist/container/Dockerfile dist/container/container.conf dist/container/omr-service-container \
	    $(OBS)/omr-service-container/

check:
	python3 -W error -m unittest discover -s tests

# Two reproducible tarballs (fixed order, owner and mtime): this project with the
# Verovio toolkit in it, and the homr branch as the package's second source, which the
# spec unpacks into engines/homr.
dist:
	test -f $(VENDOR)/verovio-toolkit-wasm.js || { echo "run 'make verovio' first" >&2; exit 1; }
	test -n "$(HOMR_REV)" || { echo "no homr checkout at $(HOMR_SRC)" >&2; exit 1; }
	grep -q '^%define homr_rev $(HOMR_REV)$$' omr-service.spec || \
	    { echo "omr-service.spec: set '%define homr_rev $(HOMR_REV)'" >&2; exit 1; }
	python3 dist/homr-snapshot.py $(HOMR_SRC) $(HOMR_REV) homr-$(HOMR_REV).tar.gz
	tar --sort=name --owner=0 --group=0 --mtime=@$$(git log -1 --format=%ct 2>/dev/null || echo 0) \
	    --exclude=__pycache__ --transform 's,^,omr-service-$(VERSION)/,' -cf - $(FILES) \
	    | gzip -n -9 > omr-service-$(VERSION).tar.gz
