DESTDIR ?=
PREFIX ?= /usr
SYSCONFDIR ?= /etc
UNITDIR ?= $(PREFIX)/lib/systemd/system
USERUNITDIR ?= $(PREFIX)/lib/systemd/user
SYSUSERSDIR ?= $(PREFIX)/lib/sysusers.d
FIREWALLDDIR ?= $(PREFIX)/lib/firewalld/services
SHAREDIR := $(PREFIX)/share/omr-service
LIBDIR := $(PREFIX)/lib/omr-service
DOCDIR ?= $(PREFIX)/share/doc/packages/omr-service

# The score view in the browser needs the Verovio toolkit (LGPL-3.0): one file with its
# WebAssembly inside. It is not in git; `make verovio` fetches this version with npm
# and checks it against its hash.
VEROVIO_VERSION := 6.4.1
VEROVIO_SHA256 := 682b0917fa3b1a4977ed69cc19615816c21a95a71334be261e64d0aa5fa8a584
VENDOR := omrsvc/static/vendor

.PHONY: all install check verovio obs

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

# Put the package files of both packages into a checkout of the OBS project (osc co
# PROJECT; osc mkpac omr-service omr-service-container the first time). Nothing is sent.
# omr-service's sources come from its _service, which fetches this project and the homr
# branch from GitHub, each at a pinned commit, and the Verovio toolkit from npm. There:
# `umask 022; osc service manualrun`, carry the Version line set_version wrote back into
# omr-service.spec, `osc ar`, look at `osc status` and `osc diff`, `osc commit`.
OBS ?= $(HOME)/osc/home:bmwiedemannai:music
# the homr commit and the Verovio toolkit the spec takes, which _service has to fetch
HOMR_REV = $(shell sed -n 's/^%define homr_rev //p' omr-service.spec)
obs:
	test -d $(OBS)/omr-service -a -d $(OBS)/omr-service-container
	test -n '$(HOMR_REV)' && grep -q '<param name="revision">$(HOMR_REV)' _service && \
	    grep -q '<param name="version">$(HOMR_REV)<' _service || \
	    { echo "_service: fetch homr at the spec's homr_rev '$(HOMR_REV)'" >&2; exit 1; }
	grep -q '/verovio-$(VEROVIO_VERSION)\.tgz<' _service && \
	    grep -q '^%define verovio_version $(VEROVIO_VERSION)$$' omr-service.spec && \
	    grep -q '^%define verovio_sha256 $(VEROVIO_SHA256)$$' omr-service.spec || \
	    { echo "omr-service.spec, _service: not Verovio $(VEROVIO_VERSION) with the hash above" >&2; exit 1; }
	cp omr-service.spec omr-service.changes _service $(OBS)/omr-service/
	cp dist/container/Dockerfile dist/container/container.conf dist/container/omr-service-container \
	    $(OBS)/omr-service-container/

check:
	python3 -W error -m unittest discover -s tests
