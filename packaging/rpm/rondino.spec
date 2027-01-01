Name:           rondino
Version:        1.0.1
Release:        1%{?dist}
Summary:        Local music player for GNOME
License:        GPL-3.0-or-later
URL:            https://github.com/teteonauta/Rondino
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3 >= 3.11
Requires:       python3-gobject
Requires:       python3-cairo
Requires:       python3-pillow
Requires:       gtk4
Requires:       libadwaita
Requires:       gstreamer1
Requires:       gstreamer1-plugins-base
Requires:       gstreamer1-plugins-good

%description
Rondino is a native local music player built for the GNOME desktop using
GTK 4, Libadwaita, and GStreamer. It features gapless playback, smooth
crossfade, ReplayGain normalization, a 10-band live equalizer, Smart
Playlists, playlist folders, synchronized lyrics, and batch metadata editing.

%prep
%autosetup -n %{name}-%{version}

%build
python3 -m compileall -q rondino

%install
install -d %{buildroot}%{_bindir}
install -d %{buildroot}%{_datadir}/rondino
install -d %{buildroot}%{_datadir}/applications
install -d %{buildroot}%{_datadir}/metainfo
install -d %{buildroot}%{_datadir}/icons/hicolor

cp -a rondino %{buildroot}%{_datadir}/rondino/
install -m 0644 data/style.css %{buildroot}%{_datadir}/rondino/style.css
cp -a data/icons/hicolor/* %{buildroot}%{_datadir}/icons/hicolor/

install -m 0644 data/io.github.teteonauta.Rondino.desktop \
    %{buildroot}%{_datadir}/applications/io.github.teteonauta.Rondino.desktop
install -m 0644 data/io.github.teteonauta.Rondino.metainfo.xml \
    %{buildroot}%{_datadir}/metainfo/io.github.teteonauta.Rondino.metainfo.xml

cat > %{buildroot}%{_bindir}/rondino <<'EOF'
#!/usr/bin/env sh
export RONDINO_DATA_DIR="/usr/share/rondino"
export PYTHONPATH="/usr/share/rondino${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m rondino "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/rondino

%files
%license LICENSE
%doc README.md
%{_bindir}/rondino
%{_datadir}/rondino/
%{_datadir}/applications/io.github.teteonauta.Rondino.desktop
%{_datadir}/metainfo/io.github.teteonauta.Rondino.metainfo.xml
%{_datadir}/icons/hicolor/*/apps/io.github.teteonauta.Rondino*
%{_datadir}/icons/hicolor/*/apps/rondino-*

%changelog
* Fri Jan 01 2027 Matheus <teteonauta@users.noreply.github.com> - 1.0.1-1
- Maintenance release 1.0.1: EN/PT i18n, lyrics source picker, Light Mode fixes, and RAM/performance optimizations

* Sun Dec 27 2026 Matheus <teteonauta@users.noreply.github.com> - 1.0.0-1
- First stable release (1.0.0)

* Sun Dec 27 2026 Matheus <teteonauta@users.noreply.github.com> - 1.0.0~beta2-1
- Second public beta release (1.0.0-beta.2)

* Sat Dec 26 2026 Matheus <teteonauta@users.noreply.github.com> - 1.0.0~beta1-1
- First public beta release (1.0.0-beta.1)
