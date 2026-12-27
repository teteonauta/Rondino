<p align="center">
  <img src="data/icons/hicolor/128x128/apps/io.github.teteonauta.Rondino.png" alt="Rondino" width="128" height="128" />
</p>

<h1 align="center">Rondino</h1>

<p align="center">
  Player e organizador de música local para GNOME, feito com GTK 4, Libadwaita e GStreamer.
</p>

<p align="center">
  <a href="https://github.com/teteonauta/Rondino/releases">
    <img src="https://img.shields.io/badge/release-v1.0.0--beta.2-blue?style=flat-square" alt="Release v1.0.0-beta.2" />
  </a>
  <a href="https://github.com/teteonauta/Rondino/wiki">
    <img src="https://img.shields.io/badge/docs-Wiki-2d7d46?style=flat-square" alt="Documentação na Wiki" />
  </a>
  <img src="https://img.shields.io/badge/GTK-4%20%2B%20Libadwaita-4a86cf?style=flat-square" alt="GTK 4 + Libadwaita" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-orange?style=flat-square" alt="Licença GPL-3.0" />
  </a>
</p>

---

O Rondino é um reprodutor de arquivos locais de áudio voltado para o desktop GNOME. O foco do projeto é reunir gerenciamento de acervo, reprodução contínua, edição de tags e letras sincronizadas em uma interface GTK 4 / Libadwaita direta.

A documentação detalhada de cada função e guia de uso está disponível na [Wiki do projeto](https://github.com/teteonauta/Rondino/wiki).

---

## O que o aplicativo faz

### Reprodução e Áudio
- **Reprodução sem pausa (Gapless)** e **transição suave (Crossfade)** com duração configurável.
- **Normalização de volume (ReplayGain)** por faixa ou por álbum, com limitador suave.
- **Equalizador de 10 bandas** em tempo real com predefinições prontas e ajustes personalizados.
- **Temporizador** para pausar automaticamente por tempo ou ao fim da música atual.
- **Opções por faixa**: horário de início e fim, lembrar última posição (útil para faixas longas/audiolivros) e ignorar no modo aleatório.
- **Identificação de qualidade do arquivo**: exibe codec, taxa de amostragem, profundidade de bits e selos *Lossless* / *Hi-Res*.

### Biblioteca e Organização
- **Tela Início**: resumo do acervo, principais escolhas, 10 mixes personalizados gerados localmente, mais ouvidas, artistas mais ouvidos, tocados recentemente, playlists e gêneros.
- **Seções da biblioteca**: *Adicionadas Recentemente*, *Artistas* (com foto e biografia), *Álbuns* (com suporte a múltiplos discos), *Músicas*, *Gêneros*, *Compositores* e *Playlists*.
- **Barra lateral configurável**: reordene ou oculte seções e ajuste o tamanho das capas e listas em 3 níveis de zoom por visualização.
- **Seleção múltipla**: selecione várias faixas ou álbuns com `Ctrl`, `Shift` ou arrastando com o mouse para enfileirar, adicionar a playlists ou remover em lote.
- **Importação organizada**: ao arrastar arquivos ou pastas para a janela, o Rondino copia as faixas e letras `.lrc` acompanhantes para `~/Músicas/Rondino/Músicas/Artista/Álbum`, evitando duplicatas mesmo após alterar capas.
- **Manutenção da biblioteca**: localiza faixas duplicadas e remove referências de arquivos apagados ou movidos no disco.

### Playlists
- **Playlists manuais e Pastas de Playlists** com reordenação por arrastar e soltar.
- **Playlists Inteligentes** com atualização automática por regras (artista, álbum, gênero, ano, avaliação de 1 a 5 estrelas, reproduções, pulos, formato e qualidade Lossless/Hi-Res).
- **Importação e exportação** em formato `.m3u` e `.m3u8`.

### Tocando Agora, Letras e Serviços Online
- **Tocando Agora** em janela ou tela cheia (`F11`), com capa em alta resolução, fundo adaptado às cores do álbum, painel de letras e fila *A Seguir* com histórico recente.
- **Letras sincronizadas** palavra por palavra / sílaba por sílaba (Enhanced LRC e TTML), sincronizadas por linha (`.lrc`) e em texto simples.
- **Serviços online opcionais** (*Configurações → Serviços*): fontes gratuitas que podem ser ativadas ou desativadas individualmente para buscar letras (**BetterLyrics**, **Unison**, **LRCMUX**, **LRCLIB**), capas e metadados (**iTunes**, **Deezer**, **MusicBrainz**) e fotos/biografias de artistas (**Deezer**, **Wikipédia**), tanto por item quanto em lote com prévia antes de aplicar.
- **Edição de metadados e gravação nas tags**: edite uma música ou um álbum inteiro (título, artista, compositor, gênero, ano, capa, letra, avaliação e classificação `E` / `C`) gravando de volta nos arquivos `.mp3`, `.flac`, `.m4a`, `.ogg` e `.opus`.

### Integração com o GNOME
- Segue o tema claro/escuro e a cor de destaque do sistema.
- Controle de mídia via MPRIS2, reprodução opcional em segundo plano ao fechar a janela e notificações ao trocar de faixa.
- Abertura direta de arquivos de áudio e playlists `.m3u`/`.m3u8` pelo gerenciador de arquivos.

---

## Capturas de Tela

| Início | Mixes e Artistas Mais Ouvidos |
| :---: | :---: |
| ![Tela Início](docs/screenshots/01-home.png) | ![Mixes Personalizados](docs/screenshots/02-home-mixes.png) |

| Tocando Agora e Letras Sincronizadas | Detalhe do Álbum |
| :---: | :---: |
| ![Tocando Agora](docs/screenshots/03-now-playing.png) | ![Detalhe do Álbum](docs/screenshots/04-album-detail.png) |

| Artistas | Grade de Álbuns |
| :---: | :---: |
| ![Artistas](docs/screenshots/05-artists.png) | ![Álbuns](docs/screenshots/06-albums-grid.png) |

| Configurações | Áudio e Equalizador |
| :---: | :---: |
| ![Configurações](docs/screenshots/07-preferences.png) | ![Equalizador](docs/screenshots/08-audio-eq.png) |

| Serviços Online | Playlists Inteligentes |
| :---: | :---: |
| ![Serviços Online](docs/screenshots/09-services.png) | ![Playlists Inteligentes](docs/screenshots/10-smart-playlist.png) |

---

## Instalação

Os pacotes prontos estão disponíveis em [Releases](https://github.com/teteonauta/Rondino/releases):

### Flatpak
```bash
flatpak install rondino-1.0.0-beta.2-x86_64.flatpak
flatpak run io.github.teteonauta.Rondino
```

### Fedora (RPM)
```bash
sudo dnf install ./rondino-1.0.0~beta2-1.noarch.rpm
```

### Ubuntu / Debian (DEB)
```bash
sudo apt install ./rondino_1.0.0~beta2-1_all.deb
```

### Executando a partir do código-fonte

Dependências no Fedora:
```bash
sudo dnf install python3-gobject python3-cairo python3-pillow gtk4 libadwaita \
  gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-ugly
```

Dependências no Ubuntu / Debian:
```bash
sudo apt install python3-gi python3-gi-cairo python3-pil gir1.2-gtk-4.0 gir1.2-adw-1 \
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-ugly
```

Para iniciar:
```bash
./run.sh
```

---

## Atalhos de Teclado

Pressione `Ctrl + ?` dentro do aplicativo para abrir a janela de atalhos.

| Atalho | Ação |
| :--- | :--- |
| `Espaço` | Reproduzir / Pausar |
| `Ctrl + →` / `Ctrl + ←` | Próxima faixa / Faixa anterior |
| `F11` | Alternar tela cheia em *Tocando Agora* |
| `Ctrl + F` | Buscar |
| `Ctrl + L` | Abrir / ocultar Letras |
| `Ctrl + U` | Abrir / ocultar fila *A Seguir* |
| `Ctrl + N` | Nova playlist |
| `Ctrl + ,` | Configurações |
| `Ctrl + ?` | Atalhos de teclado |
| `F5` / `Ctrl + R` | Atualizar biblioteca |
| `Ctrl + +` / `Ctrl + -` / `Ctrl + 0` | Ajustar tamanho das capas |
| `Ctrl + A` / `Delete` / `Esc` | Selecionar tudo / Remover selecionados / Limpar seleção |
| `Ctrl + W` / `Ctrl + Q` | Fechar janela / Sair |

---

## Testes e Empacotamento (branch `rondino-testing`)

```bash
python3 -m unittest discover -s tests -v
```

Os scripts de empacotamento (`.rpm`, `.deb` e `.flatpak`) ficam em [`packaging/`](packaging/).

---

## Licença

Distribuído sob a licença **GNU General Public License v3.0 ou posterior (GPL-3.0-or-later)**. Veja [LICENSE](LICENSE).
