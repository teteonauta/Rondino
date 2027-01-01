/* Rondino Web Page — i18n (EN/PT), Light/Dark Theme, apps.gnome.org Carousel & Lightbox */

(function () {
  "use strict";

  const I18N = {
    en: {
      "nav.interface": "Interface",
      "nav.download": "Download",
      "intro.heading": "Local music player for GNOME",
      "intro.p1": "Rondino is a desktop music player built with GTK 4, Libadwaita, and GStreamer for managing and listening to your own audio files. It keeps library organization, tag editing, and playback tools inside a native GNOME interface.",
      "intro.featuresLead": "Main features:",
      "intro.f1": "Gapless playback, equal-power crossfade, ReplayGain normalization, 10-band equalizer, and sleep timer",
      "intro.f2": "Home view with listening summary, top picks, and 10 locally generated mixes",
      "intro.f3": "Artists, Albums, Songs, Genres, Composers, Playlist Folders, and Smart Playlists",
      "intro.f4": "Now Playing view (windowed or fullscreen) with HD artwork, adaptive album colors, and synced lyrics",
      "intro.f5": "Direct audio tag writing (.mp3, .flac, .m4a, .ogg, .opus), managed drag-and-drop import, and .m3u/.m3u8 support",
      "intro.f6": "Optional online sources for lyrics, covers, metadata, and artist bios with preview before applying",
      "quick.heading": "Get started",
      "quick.getTitle": "Get the app",
      "quick.getDesc": "Download Flatpak, RPM, or DEB packages for version 1.0.1.",
      "quick.wikiTitle": "Read the Wiki",
      "quick.wikiDesc": "Documentation for playlists, audio settings, tags, and shortcuts.",
      "quick.issueTitle": "Give feedback",
      "quick.issueDesc": "Report bugs or suggest improvements on the issue tracker.",
      "quick.codeTitle": "Contribute",
      "quick.codeDesc": "Inspect the source code, tests, and packaging scripts on GitHub.",
      "explore.heading": "Explore the interface",
      "explore.light": "Light",
      "explore.dark": "Dark",
      "wt1.title": "Now Playing and synchronized lyrics",
      "wt1.p1": "Click the album artwork or open Now Playing from the header bar to switch to a focused listening view, either in a window or fullscreen (F11) with an auto-hiding top bar.",
      "wt1.p2": "The backdrop adapts to the album cover palette, while the lyrics panel supports word- and syllable-synced Enhanced LRC and TTML files alongside standard .lrc lyrics and the Up Next queue.",
      "wt2.title": "Library views and local mixes",
      "wt2.p1": "Start from Home with listening stats, top picks, and 10 mixes generated locally from your collection, or browse directly through Recently Added, Artists, Albums, Songs, Genres, and Composers.",
      "wt2.p2": "Drag audio files or folders onto the window to copy them into Rondino's managed folder, select multiple tracks or albums with Ctrl/Shift, and build rule-based Smart Playlists including Lossless and Hi-Res filters.",
      "wt3.title": "Audio engine, equalizer, and online sources",
      "wt3.p1": "A dual-deck GStreamer audio engine provides gapless transitions, equal-power crossfade, ReplayGain volume normalization, per-track start/end markers, and a 10-band live equalizer.",
      "wt3.p2": "In Services, you can individually enable free providers for lyrics (BetterLyrics, Unison, LRCMUX, LRCLIB), artwork and tags (iTunes, Deezer, MusicBrainz), and artist biographies (Wikipedia) — always showing a preview before saving.",
      "dl.title": "Download Rondino 1.0.1",
      "dl.subtitle": "Choose the package format for your Linux distribution, or run directly from source.",
      "dl.flatpakDesc": "Universal Linux bundle using the GNOME 50 runtime. Recommended for most systems.",
      "dl.rpmDesc": "Native RPM package for Fedora Workstation and RPM-based distributions.",
      "dl.debDesc": "Native DEB package for Ubuntu, Debian, and derivatives.",
      "dl.sourceTitle": "From Source",
      "dl.sourceDesc": "Run directly from Git with Python 3, GTK 4, Libadwaita, and GStreamer.",
      "dl.btnFlatpak": "Download (.flatpak)",
      "dl.btnRpm": "Download (.rpm)",
      "dl.btnDeb": "Download (.deb)",
      "dl.btnSource": "GitHub Repository",
      "dl.copy": "Copy",
      "dl.copied": "Copied",
      "dl.checksums": "SHA-256 checksums and release notes on GitHub Releases",
      "info.heading": "More Information",
      "info.releaseTitle": "Newest Release",
      "info.releaseDesc": "Version 1.0.1 with prebuilt Flatpak, RPM, and DEB packages.",
      "info.langTitle": "Languages",
      "info.langDesc": "English (default) and Portuguese, selected automatically from your system.",
      "info.licenseTitle": "License",
      "info.licenseDesc": "Free software licensed under GNU GPL-3.0-or-later.",
      "info.techTitle": "Built with",
      "footer.copy": "Local music player for GNOME · GPL-3.0-or-later",
      "footer.releases": "Releases",
      "footer.issues": "Issues",
    },
    pt: {
      "nav.interface": "Interface",
      "nav.download": "Baixar",
      "intro.heading": "Player de música local para GNOME",
      "intro.p1": "O Rondino é um player de música feito com GTK 4, Libadwaita e GStreamer para organizar e ouvir seus próprios arquivos de áudio. Ele reúne gerenciamento de biblioteca, edição de tags e recursos de reprodução em uma interface nativa do GNOME.",
      "intro.featuresLead": "Principais recursos:",
      "intro.f1": "Reprodução sem pausa, transição suave equal-power, normalização ReplayGain, equalizador de 10 bandas e temporizador",
      "intro.f2": "Tela Início com resumo de audição, principais escolhas e 10 mixes gerados localmente",
      "intro.f3": "Artistas, Álbuns, Músicas, Gêneros, Compositores, Pastas de Playlists e Playlists Inteligentes",
      "intro.f4": "Tocando Agora (em janela ou tela cheia) com arte em alta definição, cores adaptativas e letras sincronizadas",
      "intro.f5": "Gravação direta nas tags (.mp3, .flac, .m4a, .ogg, .opus), importação arrastando arquivos e suporte a .m3u/.m3u8",
      "intro.f6": "Serviços online opcionais para letras, capas, metadados e biografias com prévia antes de aplicar",
      "quick.heading": "Primeiros passos",
      "quick.getTitle": "Baixar o aplicativo",
      "quick.getDesc": "Pacotes Flatpak, RPM e DEB da versão 1.0.1.",
      "quick.wikiTitle": "Ler a Wiki",
      "quick.wikiDesc": "Documentação sobre playlists, áudio, edição de tags e atalhos.",
      "quick.issueTitle": "Enviar feedback",
      "quick.issueDesc": "Reporte problemas ou envie sugestões no rastreador de issues.",
      "quick.codeTitle": "Contribuir",
      "quick.codeDesc": "Veja o código-fonte, testes e scripts de empacotamento no GitHub.",
      "explore.heading": "Explore a interface",
      "explore.light": "Claro",
      "explore.dark": "Escuro",
      "wt1.title": "Tocando Agora e letras sincronizadas",
      "wt1.p1": "Clique na capa do álbum ou abra o Tocando Agora pela barra superior para entrar em uma visualização focada, em janela ou em tela cheia (F11) com barra superior ocultável.",
      "wt1.p2": "O fundo se adapta às cores da capa do álbum, enquanto o painel de letras suporta arquivos Enhanced LRC e TTML palavra por palavra ou sílaba por sílaba, além de .lrc padrão e da fila A Seguir.",
      "wt2.title": "Biblioteca organizada e mixes locais",
      "wt2.p1": "Comece pelo Início com estatísticas de audição, principais escolhas e 10 mixes gerados localmente a partir da sua coleção, ou navegue por Adicionadas Recentemente, Artistas, Álbuns, Músicas, Gêneros e Compositores.",
      "wt2.p2": "Arraste arquivos ou pastas para a janela para copiá-los para a pasta gerenciada do Rondino, selecione várias faixas ou álbuns com Ctrl/Shift e crie Playlists Inteligentes com filtros de qualidade Lossless e Hi-Res.",
      "wt3.title": "Motor de áudio, equalizador e serviços online",
      "wt3.p1": "Um motor GStreamer de dois decks oferece reprodução sem pausa real, transição suave equal-power, normalização ReplayGain, horários personalizados de início/fim por faixa e equalizador ao vivo de 10 bandas.",
      "wt3.p2": "Em Serviços, você pode ativar individualmente fontes gratuitas para letras (BetterLyrics, Unison, LRCMUX, LRCLIB), capas e tags (iTunes, Deezer, MusicBrainz) e biografias (Wikipédia) — sempre com prévia antes de salvar.",
      "dl.title": "Baixar Rondino 1.0.1",
      "dl.subtitle": "Escolha o pacote para sua distribuição Linux ou execute direto do código-fonte.",
      "dl.flatpakDesc": "Pacote universal para Linux usando o runtime GNOME 50. Recomendado para a maioria dos sistemas.",
      "dl.rpmDesc": "Pacote RPM nativo para Fedora Workstation e distribuições baseadas em RPM.",
      "dl.debDesc": "Pacote DEB nativo para Ubuntu, Debian e derivados.",
      "dl.sourceTitle": "Do Código-fonte",
      "dl.sourceDesc": "Execute direto do Git com Python 3, GTK 4, Libadwaita e GStreamer.",
      "dl.btnFlatpak": "Baixar (.flatpak)",
      "dl.btnRpm": "Baixar (.rpm)",
      "dl.btnDeb": "Baixar (.deb)",
      "dl.btnSource": "Repositório no GitHub",
      "dl.copy": "Copiar",
      "dl.copied": "Copiado",
      "dl.checksums": "Checksums SHA-256 e notas de lançamento nas Releases do GitHub",
      "info.heading": "Mais informações",
      "info.releaseTitle": "Versão mais recente",
      "info.releaseDesc": "Versão 1.0.1 com pacotes Flatpak, RPM e DEB.",
      "info.langTitle": "Idiomas",
      "info.langDesc": "Inglês (padrão) e português, detectados automaticamente pelo sistema.",
      "info.licenseTitle": "Licença",
      "info.licenseDesc": "Software livre sob a licença GNU GPL-3.0-or-later.",
      "info.techTitle": "Construído com",
      "footer.copy": "Player de música local para GNOME · GPL-3.0-or-later",
      "footer.releases": "Releases",
      "footer.issues": "Issues",
    },
  };

  const SCREENSHOTS = [
    {
      dark: "screenshots/01-home.png",
      light: "assets/light/01-home.png",
      caption: {
        en: "Home — listening summary, top picks, and personalized mixes",
        pt: "Início — resumo de audição, principais escolhas e mixes personalizados",
      },
    },
    {
      dark: "screenshots/03-now-playing.png",
      light: "assets/light/03-now-playing.png",
      caption: {
        en: "Now Playing — HD artwork, adaptive backdrop, and centered synchronized lyrics",
        pt: "Tocando Agora — capa em alta definição, fundo adaptativo e letras sincronizadas",
      },
    },
    {
      dark: "screenshots/04-album-detail.png",
      light: "assets/light/04-album-detail.png",
      caption: {
        en: "Album view — tracklist, multi-disc support, and header tint from the cover",
        pt: "Álbum — lista de faixas, suporte a múltiplos discos e cor do topo extraída da capa",
      },
    },
    {
      dark: "screenshots/05-artists.png",
      light: "assets/light/05-artists.png",
      caption: {
        en: "Artists — sidebar index, discography, artist photo, and biography",
        pt: "Artistas — índice lateral, discografia, foto do artista e biografia",
      },
    },
    {
      dark: "screenshots/06-albums-grid.png",
      light: "assets/light/06-albums-grid.png",
      caption: {
        en: "Albums grid — quick hover playback and multi-selection support",
        pt: "Grade de álbuns — reprodução rápida ao passar o mouse e seleção múltipla",
      },
    },
    {
      dark: "screenshots/07-preferences.png",
      light: "assets/light/07-preferences.png",
      caption: {
        en: "Preferences — Library, Appearance, Audio, and Services",
        pt: "Configurações — Biblioteca, Aparência, Áudio e Serviços",
      },
    },
    {
      dark: "screenshots/08-audio-eq.png",
      light: "screenshots/08-audio-eq.png",
      caption: {
        en: "Audio — gapless playback, crossfade, ReplayGain, and 10-band equalizer",
        pt: "Áudio — reprodução sem pausa, transição suave, ReplayGain e equalizador de 10 bandas",
      },
    },
    {
      dark: "screenshots/09-services.png",
      light: "screenshots/09-services.png",
      caption: {
        en: "Services — individually toggleable online providers for lyrics, covers, and bios",
        pt: "Serviços — fontes online opcionais para letras, capas e biografias",
      },
    },
    {
      dark: "screenshots/10-smart-playlist.png",
      light: "screenshots/10-smart-playlist.png",
      caption: {
        en: "Smart Playlists — dynamic rule editor including ratings, plays, and Lossless/Hi-Res",
        pt: "Playlists Inteligentes — editor de regras por avaliação, reproduções e Lossless/Hi-Res",
      },
    },
  ];

  let lang = detectLang();
  let shotTheme = currentPageTheme();
  let activeShot = 0;

  function detectLang() {
    const saved = localStorage.getItem("rondino-site-lang");
    if (saved === "en" || saved === "pt") return saved;
    return (navigator.language || "en").toLowerCase().startsWith("pt") ? "pt" : "en";
  }

  function currentPageTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function t(key) {
    return (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;
  }

  function applyLang() {
    document.documentElement.lang = lang === "pt" ? "pt-BR" : "en";
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const k = el.getAttribute("data-i18n");
      if (k) el.textContent = t(k);
    });
    const code = document.getElementById("lang-code");
    if (code) code.textContent = lang === "en" ? "PT" : "EN";
    renderCarousel(false);
  }

  function renderDots() {
    const wrap = document.getElementById("car-dots");
    if (!wrap) return;
    wrap.innerHTML = "";
    SCREENSHOTS.forEach((_, idx) => {
      const dot = document.createElement("button");
      dot.type = "button";
      dot.className = "car-dot" + (idx === activeShot ? " is-active" : "");
      dot.setAttribute("aria-label", "Screenshot " + (idx + 1));
      dot.addEventListener("click", () => {
        activeShot = idx;
        renderCarousel(true);
      });
      wrap.appendChild(dot);
    });
  }

  function syncShotThemeChips() {
    document.querySelectorAll("[data-shot-theme]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.getAttribute("data-shot-theme") === shotTheme);
    });
  }

  function renderCarousel(animate) {
    const item = SCREENSHOTS[activeShot];
    const img = document.getElementById("car-img");
    const cap = document.getElementById("car-caption");
    const src = shotTheme === "light" ? item.light : item.dark;
    if (cap) cap.textContent = item.caption[lang];
    document.querySelectorAll(".car-dot").forEach((d, idx) => {
      d.classList.toggle("is-active", idx === activeShot);
    });
    if (!img) return;
    if (img.getAttribute("src") === src) return;
    if (!animate) {
      img.setAttribute("src", src);
      return;
    }
    img.classList.add("is-fading");
    window.setTimeout(() => {
      img.setAttribute("src", src);
      img.classList.remove("is-fading");
    }, 90);
  }

  // Theme toggle
  document.getElementById("theme-toggle")?.addEventListener("click", () => {
    const next = currentPageTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("rondino-site-theme", next);
    shotTheme = next;
    syncShotThemeChips();
    renderCarousel(true);
  });

  // Inline screenshot Light/Dark chips
  document.querySelectorAll("[data-shot-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      shotTheme = btn.getAttribute("data-shot-theme") || "light";
      syncShotThemeChips();
      renderCarousel(true);
    });
  });

  // Language toggle
  document.getElementById("lang-toggle")?.addEventListener("click", () => {
    lang = lang === "en" ? "pt" : "en";
    localStorage.setItem("rondino-site-lang", lang);
    applyLang();
  });

  // Carousel controls
  document.getElementById("car-prev")?.addEventListener("click", () => {
    activeShot = (activeShot - 1 + SCREENSHOTS.length) % SCREENSHOTS.length;
    renderCarousel(true);
  });
  document.getElementById("car-next")?.addEventListener("click", () => {
    activeShot = (activeShot + 1) % SCREENSHOTS.length;
    renderCarousel(true);
  });

  // Lightbox
  const lb = document.getElementById("lightbox");
  const lbImg = document.getElementById("lb-img");
  const lbCap = document.getElementById("lb-caption");

  function openLightbox() {
    const item = SCREENSHOTS[activeShot];
    if (lbImg) lbImg.src = shotTheme === "light" ? item.light : item.dark;
    if (lbCap) lbCap.textContent = item.caption[lang];
    if (lb) lb.hidden = false;
    document.body.style.overflow = "hidden";
  }

  function closeLightbox() {
    if (lb) lb.hidden = true;
    document.body.style.overflow = "";
  }

  document.getElementById("car-zoom")?.addEventListener("click", openLightbox);
  document.getElementById("lb-close")?.addEventListener("click", closeLightbox);
  document.getElementById("lb-prev")?.addEventListener("click", () => {
    activeShot = (activeShot - 1 + SCREENSHOTS.length) % SCREENSHOTS.length;
    renderCarousel(false);
    openLightbox();
  });
  document.getElementById("lb-next")?.addEventListener("click", () => {
    activeShot = (activeShot + 1) % SCREENSHOTS.length;
    renderCarousel(false);
    openLightbox();
  });
  lb?.addEventListener("click", (e) => {
    if (e.target === lb) closeLightbox();
  });
  window.addEventListener("keydown", (e) => {
    if (!lb || lb.hidden) return;
    if (e.key === "Escape") closeLightbox();
    if (e.key === "ArrowLeft") {
      activeShot = (activeShot - 1 + SCREENSHOTS.length) % SCREENSHOTS.length;
      renderCarousel(false);
      openLightbox();
    }
    if (e.key === "ArrowRight") {
      activeShot = (activeShot + 1) % SCREENSHOTS.length;
      renderCarousel(false);
      openLightbox();
    }
  });

  // Copy command buttons
  document.querySelectorAll(".os-copy").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const text = btn.getAttribute("data-copy") || "";
      try {
        await navigator.clipboard.writeText(text);
        btn.textContent = t("dl.copied");
        window.setTimeout(() => {
          btn.textContent = t("dl.copy");
        }, 1600);
      } catch (_) {
        // Ignore clipboard errors
      }
    });
  });

  renderDots();
  syncShotThemeChips();
  applyLang();
})();
