/* Rondino GitHub Page — Theme, Language (EN/PT), Interactive Showcase, Install Tabs & Lightbox */

(function () {
  "use strict";

  const I18N = {
    en: {
      "nav.features": "Features",
      "nav.gallery": "Screenshots",
      "nav.install": "Download",
      "nav.wiki": "Wiki",
      "hero.badge": "Version 1.0.0 · GTK 4 & Libadwaita",
      "hero.subtitle": "A native local music player and library manager for GNOME.",
      "hero.download": "Download v1.0.0",
      "hero.source": "View Source",
      "hero.docs": "Read Wiki",
      "showcase.home": "Home",
      "showcase.nowPlaying": "Now Playing",
      "showcase.album": "Album",
      "showcase.artists": "Artists",
      "showcase.preferences": "Preferences",
      "showcase.caption.home": "Home dashboard with listening summary, top picks, and 10 locally generated personalized mixes.",
      "showcase.caption.now-playing": "Now Playing view with HD artwork, adaptive album backdrop, and centered synchronized lyrics.",
      "showcase.caption.album": "Album view with multi-disc support, adaptive header tint, and quick playback controls.",
      "showcase.caption.artists": "Artist profiles with discography, cover photos, and optional biographies.",
      "showcase.caption.preferences": "Clean Preferences organized into Library, Appearance, Audio, and Services.",
      "highlights.title": "Designed for listening",
      "highlights.lead": "Every view follows Libadwaita conventions while giving your local music collection the tools it needs.",
      "hl1.kicker": "Now Playing",
      "hl1.title": "Lyrics that move with the music",
      "hl1.body": "Open Now Playing in a window or fullscreen (F11) with high-resolution artwork, an adaptive backdrop extracted from the album cover, and centered lyrics. Rondino supports word- and syllable-synced lyrics (Enhanced LRC and TTML), standard line-synced .lrc files, and plain text.",
      "hl1.li1": "Auto-hiding top bar in fullscreen mode",
      "hl1.li2": "Side-by-side Up Next queue with recent playback history",
      "hl1.li3": "Lossless and Hi-Res audio badges with sample rate details",
      "hl2.kicker": "Library",
      "hl2.title": "Your collection, neatly organized",
      "hl2.body": "Browse by Recently Added, Artists, Albums, Songs, Genres, and Composers — or start from the Home dashboard with 10 mixes generated locally from your listening habits. Reorder or hide sidebar sections and pick your preferred grid size per view.",
      "hl2.li1": "Multi-selection with Ctrl, Shift, or drag to batch queue or remove",
      "hl2.li2": "Drop files or folders onto the window to copy into Rondino's managed folder",
      "hl2.li3": "Built for large collections with responsive virtualized views",
      "hl3.kicker": "Audio Engine",
      "hl3.title": "Gapless playback and live equalization",
      "hl3.body": "Powered by a dual-deck GStreamer pipeline with true gapless transitions, configurable equal-power crossfade, ReplayGain normalization, and a 10-band live equalizer from 29 Hz to 15 kHz.",
      "hl3.li1": "Track or album ReplayGain mode with a soft limiter",
      "hl3.li2": "Per-track start/end times, remember position, and skip when shuffling",
      "hl3.li3": "Sleep timer by duration or end of current track",
      "grid.title": "Everything local music needs",
      "grid.lead": "Optional online metadata, real tag writing, smart playlists, and full GNOME desktop integration.",
      "card1.title": "Smart Playlists & Folders",
      "card1.body": "Group playlists into folders, reorder tracks with drag and drop, or create dynamic Smart Playlists by rating, plays, skips, genre, year, codec, and Lossless/Hi-Res quality.",
      "card2.title": "Optional Online Services",
      "card2.body": "Enable free sources for lyrics (BetterLyrics, Unison, LRCMUX, LRCLIB), artwork and tags (iTunes, Deezer, MusicBrainz), and artist bios (Wikipedia) — always with a preview before applying.",
      "card3.title": "Direct Audio Tag Writing",
      "card3.body": "Edit single tracks or batch-edit whole albums — titles, covers, lyrics, star ratings, and Explicit/Clean labels — and save changes directly back into .mp3, .flac, .m4a, .ogg, and .opus files.",
      "card4.title": "Lossless & Hi-Res Aware",
      "card4.body": "Detects codec, bit depth, and sample rate automatically, surfacing clean Lossless and Hi-Res badges in Now Playing, Track Info, and Smart Playlist rules.",
      "card5.title": "Library Maintenance",
      "card5.body": "Locate duplicate tracks, clean up references to files moved or deleted from disk, and import or export standard .m3u and .m3u8 playlists.",
      "card6.title": "Native GNOME Desktop",
      "card6.body": "Follows your system light/dark style, accent color, and language (English & Portuguese). Includes MPRIS2 controls, background playback, notifications, and file manager opening.",
      "gallery.title": "Screenshots",
      "gallery.lead": "Click any screen to view it at full size.",
      "gal.home": "Home Dashboard",
      "gal.mixes": "Personalized Mixes",
      "gal.nowPlaying": "Now Playing & Lyrics",
      "gal.album": "Album Detail",
      "gal.artists": "Artists",
      "gal.albums": "Albums Grid",
      "gal.prefs": "Preferences",
      "gal.eq": "Audio & Equalizer",
      "gal.services": "Online Services",
      "gal.smart": "Smart Playlists",
      "install.title": "Get Rondino",
      "install.lead": "Prebuilt packages for Linux are available on GitHub Releases, or run directly from source.",
      "install.sourceTab": "Source",
      "install.copy": "Copy",
      "install.copied": "Copied",
      "install.allAssets": "View all v1.0.0 release assets & SHA-256 checksums →",
      "footer.note": "Free software under GPL-3.0-or-later · Built with GTK 4, Libadwaita, and GStreamer.",
      "footer.releases": "Releases",
      "footer.wiki": "Wiki",
      "footer.issues": "Issues",
    },
    pt: {
      "nav.features": "Recursos",
      "nav.gallery": "Capturas",
      "nav.install": "Baixar",
      "nav.wiki": "Wiki",
      "hero.badge": "Versão 1.0.0 · GTK 4 e Libadwaita",
      "hero.subtitle": "Um player de música local e gerenciador de biblioteca nativo para GNOME.",
      "hero.download": "Baixar v1.0.0",
      "hero.source": "Código-fonte",
      "hero.docs": "Ver Wiki",
      "showcase.home": "Início",
      "showcase.nowPlaying": "Tocando Agora",
      "showcase.album": "Álbum",
      "showcase.artists": "Artistas",
      "showcase.preferences": "Configurações",
      "showcase.caption.home": "Tela inicial com resumo de audição, principais escolhas e 10 mixes personalizados gerados localmente.",
      "showcase.caption.now-playing": "Tocando Agora com capa em alta resolução, fundo adaptativo do álbum e letras sincronizadas centralizadas.",
      "showcase.caption.album": "Visualização de álbum com suporte a múltiplos discos, cor adaptativa no topo e controles rápidos.",
      "showcase.caption.artists": "Página de artistas com discografia, fotos e biografias opcionais.",
      "showcase.caption.preferences": "Configurações organizadas em Biblioteca, Aparência, Áudio e Serviços.",
      "highlights.title": "Feito para ouvir música",
      "highlights.lead": "Cada tela segue as diretrizes do Libadwaita, reunindo tudo o que uma biblioteca local precisa.",
      "hl1.kicker": "Tocando Agora",
      "hl1.title": "Letras que acompanham a música",
      "hl1.body": "Abra o Tocando Agora em janela ou tela cheia (F11) com capa em alta definição, fundo dinâmico extraído das cores do álbum e letras centralizadas. Suporta letras palavra por palavra e sílaba por sílaba (Enhanced LRC e TTML), .lrc tradicional e texto simples.",
      "hl1.li1": "Barra superior ocultável automaticamente em tela cheia",
      "hl1.li2": "Fila A Seguir ao lado da capa com histórico recente de reprodução",
      "hl1.li3": "Selos Lossless e Hi-Res com taxa de amostragem e codec",
      "hl2.kicker": "Biblioteca",
      "hl2.title": "Sua coleção sempre organizada",
      "hl2.body": "Navegue por Adicionadas Recentemente, Artistas, Álbuns, Músicas, Gêneros e Compositores — ou comece pelo Início com 10 mixes gerados localmente a partir do que você ouve. Reordene ou oculte itens da barra lateral e ajuste o zoom por visualização.",
      "hl2.li1": "Seleção múltipla com Ctrl, Shift ou arraste para enfileirar ou remover em lote",
      "hl2.li2": "Arraste arquivos ou pastas para copiar para a biblioteca gerenciada do Rondino",
      "hl2.li3": "Preparado para coleções grandes com listas rápidas e responsivas",
      "hl3.kicker": "Motor de Áudio",
      "hl3.title": "Reprodução sem pausa e equalizador ao vivo",
      "hl3.body": "Baseado em GStreamer com dois decks para reprodução sem pausa real, transição suave equal-power configurável, normalização ReplayGain e equalizador ao vivo de 10 bandas (29 Hz a 15 kHz).",
      "hl3.li1": "ReplayGain por faixa ou por álbum com limitador suave",
      "hl3.li2": "Início e fim personalizados por faixa, lembrar posição e pular no aleatório",
      "hl3.li3": "Temporizador por duração ou ao terminar a faixa atual",
      "grid.title": "Tudo o que sua coleção local precisa",
      "grid.lead": "Metadados online opcionais, gravação direta nas tags, playlists inteligentes e integração nativa ao GNOME.",
      "card1.title": "Playlists Inteligentes e Pastas",
      "card1.body": "Agrupe playlists em pastas, reordene faixas arrastando ou crie Playlists Inteligentes por avaliação, reproduções, pulos, gênero, ano, formato e qualidade Lossless/Hi-Res.",
      "card2.title": "Serviços Online Opcionais",
      "card2.body": "Ative fontes gratuitas para letras (BetterLyrics, Unison, LRCMUX, LRCLIB), capas e metadados (iTunes, Deezer, MusicBrainz) e biografias (Wikipédia) — sempre com prévia antes de aplicar.",
      "card3.title": "Gravação Direta nas Tags",
      "card3.body": "Edite faixas individuais ou álbuns inteiros — títulos, capas, letras, estrelas e classificação Explícito/Limpo — gravando direto em .mp3, .flac, .m4a, .ogg e .opus.",
      "card4.title": "Detecção Lossless e Hi-Res",
      "card4.body": "Identifica codec, profundidade de bits e taxa de amostragem automaticamente, exibindo selos discretos no Tocando Agora, Informações da Faixa e regras de Playlists Inteligentes.",
      "card5.title": "Manutenção da Biblioteca",
      "card5.body": "Encontre faixas duplicadas, limpe referências a arquivos movidos ou removidos do disco e importe ou exporte playlists .m3u e .m3u8.",
      "card6.title": "Integração Nativa ao GNOME",
      "card6.body": "Segue o tema claro/escuro, cor de destaque e idioma do sistema (inglês e português). Inclui controles MPRIS2, reprodução em segundo plano, notificações e abertura direta pelo gerenciador de arquivos.",
      "gallery.title": "Capturas de tela",
      "gallery.lead": "Clique em qualquer imagem para ampliar.",
      "gal.home": "Início",
      "gal.mixes": "Mixes Personalizados",
      "gal.nowPlaying": "Tocando Agora e Letras",
      "gal.album": "Detalhes do Álbum",
      "gal.artists": "Artistas",
      "gal.albums": "Grade de Álbuns",
      "gal.prefs": "Configurações",
      "gal.eq": "Áudio e Equalizador",
      "gal.services": "Serviços Online",
      "gal.smart": "Playlists Inteligentes",
      "install.title": "Instalar o Rondino",
      "install.lead": "Pacotes prontos para Linux disponíveis nas Releases do GitHub, ou execute direto do código-fonte.",
      "install.sourceTab": "Código-fonte",
      "install.copy": "Copiar",
      "install.copied": "Copiado",
      "install.allAssets": "Ver todos os pacotes da v1.0.0 e checksums SHA-256 →",
      "footer.note": "Software livre sob licença GPL-3.0-or-later · Feito com GTK 4, Libadwaita e GStreamer.",
      "footer.releases": "Releases",
      "footer.wiki": "Wiki",
      "footer.issues": "Issues",
    },
  };

  const SHOWCASE_VIEWS = {
    home: { dark: "screenshots/01-home.png", light: "assets/light/01-home.png" },
    "now-playing": { dark: "screenshots/03-now-playing.png", light: "assets/light/03-now-playing.png" },
    album: { dark: "screenshots/04-album-detail.png", light: "assets/light/04-album-detail.png" },
    artists: { dark: "screenshots/05-artists.png", light: "assets/light/05-artists.png" },
    preferences: { dark: "screenshots/07-preferences.png", light: "assets/light/07-preferences.png" },
  };

  const INSTALL_OPTIONS = {
    flatpak: {
      heading: { en: "Flatpak", pt: "Flatpak" },
      desc: {
        en: "Works across Linux distributions using the GNOME 48 runtime.",
        pt: "Funciona em diversas distribuições Linux usando o runtime GNOME 48.",
      },
      dlHref: "https://github.com/teteonauta/Rondino/releases/download/v1.0.0/rondino-1.0.0-x86_64.flatpak",
      dlLabel: { en: "Download .flatpak", pt: "Baixar .flatpak" },
      cmd: "flatpak install rondino-1.0.0-x86_64.flatpak\nflatpak run io.github.teteonauta.Rondino",
    },
    rpm: {
      heading: { en: "Fedora / RPM", pt: "Fedora / RPM" },
      desc: {
        en: "Native package for Fedora and RPM-based distributions.",
        pt: "Pacote nativo para Fedora e distribuições baseadas em RPM.",
      },
      dlHref: "https://github.com/teteonauta/Rondino/releases/download/v1.0.0/rondino-1.0.0-1.noarch.rpm",
      dlLabel: { en: "Download .rpm", pt: "Baixar .rpm" },
      cmd: "sudo dnf install ./rondino-1.0.0-1.noarch.rpm",
    },
    deb: {
      heading: { en: "Ubuntu / Debian", pt: "Ubuntu / Debian" },
      desc: {
        en: "Native package for Ubuntu, Debian, and derivatives.",
        pt: "Pacote nativo para Ubuntu, Debian e derivados.",
      },
      dlHref: "https://github.com/teteonauta/Rondino/releases/download/v1.0.0/rondino_1.0.0-1_all.deb",
      dlLabel: { en: "Download .deb", pt: "Baixar .deb" },
      cmd: "sudo apt install ./rondino_1.0.0-1_all.deb",
    },
    source: {
      heading: { en: "Run from Source", pt: "Executar do Código-fonte" },
      desc: {
        en: "Clone the repository and launch directly with Python 3, GTK 4, Libadwaita, and GStreamer.",
        pt: "Clone o repositório e execute direto com Python 3, GTK 4, Libadwaita e GStreamer.",
      },
      dlHref: "https://github.com/teteonauta/Rondino",
      dlLabel: { en: "Open Repository", pt: "Abrir Repositório" },
      cmd: "git clone https://github.com/teteonauta/Rondino.git\ncd Rondino\n./run.sh",
    },
  };

  let currentLang = detectLang();
  let currentView = "home";
  let currentInstall = "flatpak";
  let lbIndex = 0;

  function detectLang() {
    const saved = localStorage.getItem("rondino-site-lang");
    if (saved === "en" || saved === "pt") return saved;
    const nav = (navigator.language || "en").toLowerCase();
    return nav.startsWith("pt") ? "pt" : "en";
  }

  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function t(key) {
    return (I18N[currentLang] && I18N[currentLang][key]) || I18N.en[key] || key;
  }

  function applyLanguage() {
    document.documentElement.lang = currentLang === "pt" ? "pt-BR" : "en";
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (key) el.textContent = t(key);
    });
    const langLabel = document.getElementById("lang-label");
    if (langLabel) langLabel.textContent = currentLang === "en" ? "PT" : "EN";
    updateShowcase(false);
    updateInstallPanel();
  }

  function updateThemeImages() {
    const theme = currentTheme();
    document.querySelectorAll("#gallery-grid img[data-dark]").forEach((img) => {
      const target = img.getAttribute(theme === "light" ? "data-light" : "data-dark");
      if (target && img.getAttribute("src") !== target) {
        img.setAttribute("src", target);
      }
    });
    updateShowcase(false);
  }

  function updateShowcase(animate) {
    const img = document.getElementById("hero-preview-img");
    const caption = document.getElementById("hero-preview-caption");
    const view = SHOWCASE_VIEWS[currentView] || SHOWCASE_VIEWS.home;
    const nextSrc = currentTheme() === "light" ? view.light : view.dark;

    if (caption) {
      caption.textContent = t("showcase.caption." + currentView);
    }
    if (!img) return;
    if (img.getAttribute("src") === nextSrc) return;

    if (!animate) {
      img.setAttribute("src", nextSrc);
      return;
    }
    img.classList.add("is-fading");
    window.setTimeout(() => {
      img.setAttribute("src", nextSrc);
      img.classList.remove("is-fading");
    }, 110);
  }

  function updateInstallPanel() {
    const opt = INSTALL_OPTIONS[currentInstall] || INSTALL_OPTIONS.flatpak;
    const h = document.getElementById("install-heading");
    const d = document.getElementById("install-desc");
    const btn = document.getElementById("install-dl-btn");
    const lbl = document.getElementById("install-dl-label");
    const cmd = document.getElementById("install-cmd");
    if (h) h.textContent = opt.heading[currentLang];
    if (d) d.textContent = opt.desc[currentLang];
    if (btn) btn.setAttribute("href", opt.dlHref);
    if (lbl) lbl.textContent = opt.dlLabel[currentLang];
    if (cmd) cmd.textContent = opt.cmd;
  }

  // Event bindings
  document.getElementById("theme-toggle")?.addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("rondino-site-theme", next);
    updateThemeImages();
  });

  document.getElementById("lang-toggle")?.addEventListener("click", () => {
    currentLang = currentLang === "en" ? "pt" : "en";
    localStorage.setItem("rondino-site-lang", currentLang);
    applyLanguage();
  });

  document.querySelectorAll(".hero-showcase .adw-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".hero-showcase .adw-toggle").forEach((b) => {
        b.classList.remove("is-active");
        b.setAttribute("aria-selected", "false");
      });
      btn.classList.add("is-active");
      btn.setAttribute("aria-selected", "true");
      currentView = btn.getAttribute("data-view") || "home";
      updateShowcase(true);
    });
  });

  document.querySelectorAll(".install-tabs .adw-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".install-tabs .adw-toggle").forEach((b) => {
        b.classList.remove("is-active");
        b.setAttribute("aria-selected", "false");
      });
      btn.classList.add("is-active");
      btn.setAttribute("aria-selected", "true");
      currentInstall = btn.getAttribute("data-install") || "flatpak";
      updateInstallPanel();
    });
  });

  document.getElementById("copy-cmd")?.addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    const cmd = document.getElementById("install-cmd")?.textContent || "";
    try {
      await navigator.clipboard.writeText(cmd);
      btn.textContent = t("install.copied");
      window.setTimeout(() => {
        btn.textContent = t("install.copy");
      }, 1600);
    } catch (_) {
      // Clipboard API unavailable
    }
  });

  // Lightbox
  const galleryButtons = Array.from(document.querySelectorAll("#gallery-grid .gallery-item"));
  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lb-img");
  const lbCap = document.getElementById("lb-caption");

  function openLightbox(idx) {
    lbIndex = (idx + galleryButtons.length) % galleryButtons.length;
    const btn = galleryButtons[lbIndex];
    const img = btn.querySelector("img");
    const cap = btn.querySelector("span");
    if (lbImg && img) {
      lbImg.src = img.getAttribute("src") || "";
      lbImg.alt = img.alt || "";
    }
    if (lbCap && cap) lbCap.textContent = cap.textContent || "";
    if (lightbox) lightbox.hidden = false;
    document.body.style.overflow = "hidden";
  }

  function closeLightbox() {
    if (lightbox) lightbox.hidden = true;
    document.body.style.overflow = "";
  }

  galleryButtons.forEach((btn, idx) => {
    btn.addEventListener("click", () => openLightbox(idx));
  });
  document.getElementById("lb-close")?.addEventListener("click", closeLightbox);
  document.getElementById("lb-prev")?.addEventListener("click", () => openLightbox(lbIndex - 1));
  document.getElementById("lb-next")?.addEventListener("click", () => openLightbox(lbIndex + 1));
  lightbox?.addEventListener("click", (e) => {
    if (e.target === lightbox) closeLightbox();
  });
  window.addEventListener("keydown", (e) => {
    if (!lightbox || lightbox.hidden) return;
    if (e.key === "Escape") closeLightbox();
    if (e.key === "ArrowLeft") openLightbox(lbIndex - 1);
    if (e.key === "ArrowRight") openLightbox(lbIndex + 1);
  });

  // Scroll reveal
  const reveals = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            io.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12 }
    );
    reveals.forEach((el) => io.observe(el));
  } else {
    reveals.forEach((el) => el.classList.add("is-visible"));
  }

  // Initial sync
  applyLanguage();
  updateThemeImages();
})();
