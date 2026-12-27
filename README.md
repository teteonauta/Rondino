<p align="center">
  <img src="data/icons/hicolor/128x128/apps/io.github.teteonauta.Rondino.png" alt="Rondino" width="128" height="128" />
</p>

<h1 align="center">Rondino</h1>

<p align="center">
  Player de música local para GNOME feito com GTK 4, Libadwaita e GStreamer.
</p>

<p align="center">
  <a href="https://github.com/teteonauta/Rondino/releases">
    <img src="https://img.shields.io/badge/release-v1.0.0--beta.2-blue?style=flat-square" alt="Release v1.0.0-beta.2" />
  </a>
  <img src="https://img.shields.io/badge/GTK-4%20%2B%20Libadwaita-4a86cf?style=flat-square" alt="GTK 4 + Libadwaita" />
  <img src="https://img.shields.io/badge/Audio-GStreamer-26a269?style=flat-square" alt="GStreamer" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-orange?style=flat-square" alt="Licença GPL-3.0" />
  </a>
</p>

---

## Sobre

O **Rondino** é um player e organizador de músicas locais pensado para o GNOME. Ele combina gerenciamento completo de biblioteca, reprodução de alta fidelidade e integração nativa com o sistema em uma interface limpa e responsiva.

---

## Recursos

### Áudio
- **Reprodução sem pausa (Gapless)** e **transição suave (Crossfade)** ajustável entre faixas.
- **Normalização de volume (ReplayGain)** por faixa ou por álbum.
- **Equalizador de 10 bandas** em tempo real com presets prontos.
- **Temporizador de sono** por tempo ou ao fim da música atual.
- **Identificação de áudio Lossless e Hi-Res** (codec, taxa de amostragem e profundidade de bits).

### Biblioteca e Playlists
- **Tela Início** unificada com principais escolhas, mixes personalizados gerados automaticamente, mais ouvidas, tocados recentemente, playlists e gêneros em alta.
- **Navegação completa** por *Álbuns*, *Artistas*, *Músicas*, *Gêneros*, *Compositores* e *Playlists*, com barra lateral personalizável e seleção múltipla (`Ctrl`, `Shift` ou arraste) para ações em lote.
- **Playlists Inteligentes** com regras por artista, gênero, ano, avaliação (1–5 estrelas), reproduções, pulos, qualidade de áudio e formato.
- **Pastas de Playlists** e **importação/exportação `.m3u` / `.m3u8`**.
- **Importação organizada por arrastar e soltar** diretamente para a pasta gerenciada do Rondino (`Rondino/Músicas/Artista/Álbum`), preservando letras `.lrc` acompanhantes.
- **Edição individual e em lote** de metadados, capas, letras e opções por faixa, com gravação direta nas tags dos arquivos.
- **Serviços online opcionais** (BetterLyrics, Unison, LRCMUX, LRCLIB, Deezer, iTunes, MusicBrainz e Wikipédia) com prévia antes de aplicar capas em alta definição, metadados, letras, fotos e biografias de artistas.
- **Manutenção da Biblioteca** para encontrar faixas duplicadas e limpar referências de arquivos removidos.

### Tocando Agora e Desktop
- **Modo Tocando Agora** em janela ou tela cheia, com capas em alta definição, fundo dinâmico baseado na capa do álbum, fila *A Seguir* reordenável e histórico recente.
- **Letras sincronizadas palavra por palavra / sílaba por sílaba** (Enhanced LRC e TTML), sincronizadas por linha (`.lrc`) e em texto simples.
- **Integração com o GNOME**: tema claro/escuro, cor de destaque do sistema, animações fluidas para monitores de alta taxa de atualização, MPRIS2, notificações, abrir arquivos pelo gerenciador de arquivos e arrastar e soltar na janela.

---

## Capturas de Tela

| Início | Tocando Agora e Letras |
| :---: | :---: |
| ![Tela Início](docs/screenshots/01-home.png) | ![Tocando Agora](docs/screenshots/02-now-playing.png) |

| Detalhe do Álbum | Artistas |
| :---: | :---: |
| ![Detalhe do Álbum](docs/screenshots/03-album-detail.png) | ![Artistas](docs/screenshots/08-artists.png) |

| Configurações | Áudio e Equalizador |
| :---: | :---: |
| ![Configurações](docs/screenshots/04-preferences.png) | ![Áudio e Equalizador](docs/screenshots/05-audio-eq.png) |

| Playlists Inteligentes | Resumo de Audição |
| :---: | :---: |
| ![Playlists Inteligentes](docs/screenshots/06-smart-playlist.png) | ![Resumo de Audição](docs/screenshots/07-replay.png) |

---

## Instalação

Baixe o instalador na página de [Releases](https://github.com/teteonauta/Rondino/releases):

### Flatpak
```bash
flatpak install rondino-1.0.0-beta.2-x86_64.flatpak
flatpak run io.github.teteonauta.Rondino
```

### Fedora / RPM
```bash
sudo dnf install ./rondino-1.0.0~beta2-1.noarch.rpm
```

### Ubuntu / Debian / DEB
```bash
sudo apt install ./rondino_1.0.0~beta2-1_all.deb
```

### Código-fonte

No Fedora:
```bash
sudo dnf install python3-gobject python3-cairo python3-pillow gtk4 libadwaita \
  gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-ugly
```

No Ubuntu / Debian:
```bash
sudo apt install python3-gi python3-gi-cairo python3-pil gir1.2-gtk-4.0 gir1.2-adw-1 \
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-ugly
```

Execute localmente com:
```bash
./run.sh
```

---

## Atalhos de Teclado

Pressione `Ctrl + ?` no aplicativo para ver todos os atalhos.

| Atalho | Ação |
| :--- | :--- |
| `Espaço` | Reproduzir / Pausar |
| `Ctrl + →` / `Ctrl + ←` | Próxima faixa / Faixa anterior |
| `F11` | Tela cheia em *Tocando Agora* |
| `Ctrl + F` | Buscar |
| `Ctrl + L` | Letras |
| `Ctrl + U` | Fila *A Seguir* |
| `Ctrl + N` | Nova playlist |
| `Ctrl + ,` | Configurações |
| `Ctrl + ?` | Atalhos de teclado |
| `F5` / `Ctrl + R` | Atualizar biblioteca |
| `Ctrl + +` / `Ctrl + -` / `Ctrl + 0` | Tamanho das capas |
| `Ctrl + W` / `Ctrl + Q` | Fechar janela / Sair |

---

## Testes e Empacotamento (branch `rondino-testing`)

```bash
python3 -m unittest discover -s tests -v
```

Os scripts de empacotamento (`.rpm`, `.deb` e `.flatpak`) estão em [`packaging/`](packaging/).

---

## Licença

Distribuído sob a licença **GNU General Public License v3.0 ou posterior (GPL-3.0-or-later)**. Veja [LICENSE](LICENSE).
