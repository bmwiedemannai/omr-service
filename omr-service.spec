#
# spec file for package omr-service
#
# Copyright (c) 2026 Bernhard M. Wiedemann
#
# All modifications and additions to the file contributed by third parties
# remain the property of their copyright owners, unless otherwise agreed
# upon. The license for this file, and modifications and additions to the
# file, is the same license as for the pristine package itself (unless the
# license for the pristine package is not an Open Source License, in which
# case the license is the MIT License).

# the commit of the homr branch in Source1, the revision _service fetches (make obs
# checks that they agree)
%define homr_rev 247996de7a
# the Verovio toolkit of the score view: one file of the npm package in Source2, checked
# against the hash `make verovio` checks
%define verovio_version 6.4.1
%define verovio_sha256 682b0917fa3b1a4977ed69cc19615816c21a95a71334be261e64d0aa5fa8a584

Name:           omr-service
Version:        0.1.0+git20261231.ff552f3
Release:        0
Summary:        Web service that reads photos of sheet music into MusicXML and LilyPond
# omr-service and homr: AGPL-3.0-or-later / AGPL-3.0-only; the Verovio toolkit of the
# score view (omrsvc/static/vendor): LGPL-3.0-only
License:        AGPL-3.0-or-later AND AGPL-3.0-only AND LGPL-3.0-only
URL:            https://github.com/bmwiedemannai/omr-service
# the sources come from _service (osc service manualrun)
Source0:        %{name}-%{version}.tar.xz
Source1:        homr-%{homr_rev}.tar.xz
Source2:        https://registry.npmjs.org/verovio/-/verovio-%{verovio_version}.tgz
BuildRequires:  python3 >= 3.11
BuildRequires:  python3-Pillow
BuildRequires:  python3-numpy
# tests of the variant stage
BuildRequires:  python3-opencv
BuildRequires:  sysuser-tools
BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.11
# the pipeline stages that run on the service host
Requires:       python3-Pillow
Requires:       python3-numpy
# omr-service-setup builds homr's Python environment
Requires:       python3-pip
Requires:       util-linux
%sysusers_requires
%{?systemd_requires}
# lyrics, title and part names; add tesseract-ocr-traineddata-* for other languages
Recommends:     tesseract-ocr
Recommends:     tesseract-ocr-traineddata-german
Recommends:     tesseract-ocr-traineddata-english
# engraving and PDF pages, where they do not run on a farm
Recommends:     lilypond
Recommends:     poppler-tools
# LilyPond's text fonts: without them a PDF differs from one engraved elsewhere
Recommends:     urw-base35-fonts-C059
Recommends:     urw-base35-fonts-NimbusSans
Recommends:     urw-base35-fonts-NimbusMonoPS
# the variant stage (omrpipe variants), which also needs the map reader e11-reader
Recommends:     python3-opencv
# stages with run = farm
Suggests:       music-farm
Suggests:       firewalld
BuildArch:      noarch

%description
omr-service takes photos or scans of sheet music (several parts, several
photos of one page) and returns MusicXML, LilyPond and PDF together with a
list of the bars and text lines that should be double-checked, each with its
reasons and a crop of the page. It is meant for a few trusted users, each
with a token, and has a web page and an HTTP API.

The package brings the reader homr along as source (a branch with the
changes this service needs). Its Python packages and models are not in the
package: omr-service-setup fetches them once from PyPI and GitHub, in the
versions the results were measured with.

As a system service:
  * systemctl enable --now omr-service    (the first start runs omr-service-setup:
                                           a few minutes, needs the network)
  * sudo -u omr-service omr-service --new-token NAME     prints the user's token
  * http://127.0.0.1:8770/ ; settings in /etc/omr-service/omr-service.conf
  * for other hosts: bind = 0.0.0.0 there (or a reverse proxy with TLS), then
    firewall-cmd --permanent --add-service=omr-service && firewall-cmd --reload

For one user, with their own engine checkouts or a music-farm: copy
%{_docdir}/%{name}/omr-service.conf.example to ~/.config/omr-service/omr-service.conf
and run systemctl --user enable --now omr-service.

%prep
%autosetup
# omrsvc/static/vendor as `make verovio` fills it; a toolkit with another hash stops the build
tar -xzOf %{SOURCE2} package/dist/verovio-toolkit-wasm.js > verovio-toolkit-wasm.js
echo "%{verovio_sha256}  verovio-toolkit-wasm.js" | sha256sum -c - || exit 1
install -D -m 644 verovio-toolkit-wasm.js omrsvc/static/vendor/verovio-toolkit-wasm.js
rm verovio-toolkit-wasm.js
printf 'verovio %s, LGPL-3.0-only, https://www.verovio.org, from the npm package\n' \
    %{verovio_version} > omrsvc/static/vendor/verovio.txt
# homr in engines/homr: what it needs at run time (_service picks it), and VERSION = the commit
mkdir -p engines/homr
tar -xJf %{SOURCE1} -C engines/homr --strip-components=1
echo %{homr_rev} > engines/homr/VERSION

%build
%sysusers_generate_pre dist/omr-service.sysusers omr-service omr-service.conf

%install
%make_install UNITDIR=%{_unitdir} USERUNITDIR=%{_userunitdir} SYSUSERSDIR=%{_sysusersdir} \
    SYSCONFDIR=%{_sysconfdir} DOCDIR=%{_docdir}/%{name} FIREWALLDDIR=%{_prefix}/lib/firewalld/services
install -d %{buildroot}%{_sbindir}
ln -s service %{buildroot}%{_sbindir}/rcomr-service

%check
make check

%pre -f omr-service.pre
%service_add_pre omr-service.service

%post
%service_add_post omr-service.service
%systemd_user_post omr-service.service

%preun
%service_del_preun omr-service.service
%systemd_user_preun omr-service.service

%postun
%service_del_postun omr-service.service
%systemd_user_postun omr-service.service

%files
%license LICENSE
%doc README.md DESIGN.md
%{_docdir}/%{name}/omr-service.conf.example
%{_docdir}/%{name}/farm
%dir %attr(0750,root,omr-service) %{_sysconfdir}/omr-service
%config(noreplace) %attr(0640,root,omr-service) %{_sysconfdir}/omr-service/omr-service.conf
%{_bindir}/omr-service
%{_bindir}/omr-service-setup
%{_bindir}/omrpipe
%{_sbindir}/rcomr-service
%{_prefix}/lib/omr-service
%{_datadir}/omr-service
%{_unitdir}/omr-service.service
%{_userunitdir}/omr-service.service
%{_sysusersdir}/omr-service.conf
%dir %{_prefix}/lib/firewalld
%dir %{_prefix}/lib/firewalld/services
%{_prefix}/lib/firewalld/services/omr-service.xml

%changelog
