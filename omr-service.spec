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

Name:           omr-service
Version:        0.0.1
Release:        0
Summary:        Web service that reads photos of sheet music into MusicXML and LilyPond
License:        AGPL-3.0-or-later
URL:            https://build.opensuse.org/package/show/home:bmwiedemannai:music/omr-service
Source0:        %{name}-%{version}.tar.gz
BuildRequires:  python3 >= 3.11
BuildRequires:  python3-Pillow
BuildRequires:  python3-numpy
BuildRequires:  systemd-rpm-macros
Requires:       python3 >= 3.11
# the pipeline stages that run on the service host
Requires:       python3-Pillow
Requires:       python3-numpy
# lyrics, title and part names; add tesseract-ocr-traineddata-* for other languages
Recommends:     tesseract-ocr
Recommends:     tesseract-ocr-traineddata-german
# engraving and PDF pages, where they do not run on the farm
Recommends:     lilypond
Recommends:     poppler-tools
# stages with run = farm
Recommends:     music-farm
BuildArch:      noarch

%description
omr-service takes photos or scans of sheet music (several parts, several
photos of one page) and returns MusicXML, LilyPond and PDF together with a
list of the bars and text lines that should be double-checked, each with its
reasons and a crop of the page.

It runs the readers (homr, optionally Audiveris and a notehead detector) as
stages, on this host or through music-farm, for a few trusted users with a
token each. The readers themselves are not part of this package: they are
checkouts named in the configuration.

After installation, as the user who is to run it:
  * copy %{_docdir}/%{name}/omr-service.conf.example to
    ~/.config/omr-service/omr-service.conf (mode 600) and add a token
  * systemctl --user enable --now omr-service

%prep
%autosetup

%build

%install
%make_install USERUNITDIR=%{_userunitdir} DOCDIR=%{_docdir}/%{name}

%check
make check

%post
%systemd_user_post omr-service.service

%preun
%systemd_user_preun omr-service.service

%postun
%systemd_user_postun omr-service.service

%files
%license LICENSE
%doc README.md DESIGN.md
%{_docdir}/%{name}/omr-service.conf.example
%{_docdir}/%{name}/farm
%{_bindir}/omr-service
%{_bindir}/omrpipe
%{_prefix}/lib/omr-service
%{_userunitdir}/omr-service.service

%changelog
