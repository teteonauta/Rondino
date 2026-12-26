<p align="center">
  <img src="data/icons/hicolor/128x128/apps/io.github.teteonauta.Rondino.png" alt="Rondino" width="128" height="128" />
</p>

<h1 align="center">Rondino</h1>

<p align="center">
  Player de música local para GNOME construído com GTK 4, Libadwaita e GStreamer.
</p>

<p align="center">
  <a href="https://github.com/teteonauta/Rondino/releases">
    <img src="https://img.shields.io/badge/release-v1.0.0--beta.1-blue?style=flat-square" alt="Release v1.0.0-beta.1" />
  </a>
  <img src="https://img.shields.io/badge/GTK-4%20%2B%20Libadwaita-4a86cf?style=flat-square" alt="GTK 4 + Libadwaita" />
  <img src="https://img.shields.io/badge/Audio-GStreamer-26a269?style=flat-square" alt="GStreamer" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-orange?style=flat-square" alt="Licença GPL-3.0" />
  </a>
</p>

---

## Visão Geral

O **Rondino** é um reprodutor e gerenciador de biblioteca musical local projetado para se integrar de forma nativa ao ambiente **GNOME** (tema claro, tema escuro, cor de destaque do sistema, gestos, MPRIS2 e notificações). Ele reúne recursos avançados de organização de acervo e reprodução de áudio em uma interface limpa e responsiva, otimizada tanto para bibliotecas pequenas quanto para acervos com dezenas de milhares de faixas.

---

## Principais Recursos

### Motor de Áudio
- **Reprodução sem pausa (Gapless)** com dois decks GStreamer independentes.
- **Transição suave (Crossfade)** ajustável de 1 a 12 segundos com curva de potência igual.
- **Normalização de volume (ReplayGain)** com suporte a modo por faixa ou por álbum e limitador suave para evitar distorção.
- **Equalizador gráfico de 10 bandas** em tempo real (29 Hz a 15 kHz) com presets prontos e ajuste manual.
- **Temporizador de sono** por contagem regressiva (com fade-out gradual) ou ao fim da faixa atual.
- **Detecção automática de qualidade de áudio**: identifica arquivos **Lossless** e **Hi-Res Lossless** (codec, taxa de amostragem e profundidade de bits).

### Organização de Biblioteca
- **Tela Início dinâmica**: destaques editoriais, tocados recentemente, suas mais ouvidas, playlists, adicionadas recentemente, descobertas do acervo e gêneros.
- **Navegação completa**: *Início*, *Adicionadas Recentemente*, *Artistas*, *Álbuns*, *Músicas*, *Gêneros*, *Compositores* e *Playlists*, com reordenação e ocultação de seções na barra lateral.
- **Playlists Inteligentes**: regras combináveis (*todas* ou *qualquer uma*) por artista, título, álbum, gênero, compositor, **qualidade de áudio (Lossless / Hi-Res)**, formato/codec, bits, taxa de amostragem, avaliação (0–5 estrelas), reproduções, pulos, duração, ano, data de adição e favoritas.
- **Pastas de Playlists** e **importação/exportação `.m3u` / `.m3u8`**.
- **Edição individual e em lote**: altere metadados, capas (com histórico), letras e opções por faixa (horário de início/fim, lembrar posição e pular no aleatório), com gravação opcional de tags diretamente nos arquivos no disco.
- **Manutenção da Biblioteca**: localiza músicas duplicadas (com envio seguro para a Lixeira) e limpa referências órfãs de arquivos removidos ou movidos.
- **Resumo de Audição**: estatísticas locais com tempo estimado ouvido, perfil de qualidade do acervo e listas de artistas, álbuns e músicas mais tocadas.

### Tocando Agora, Letras e Integração com o Desktop
- **Modo Tocando Agora (janela e tela cheia)**: fundo animado extraído da paleta real da capa — incluindo paletas monocromáticas para álbuns em preto e branco —, barra superior retrátil em tela cheia, fila **A Seguir** com reordenação por arrastar e soltar e histórico recente da sessão.
- **Letras sincronizadas (`.lrc`) e em texto**: leitura de letras embutidas ou arquivos `.lrc` na pasta, além de busca sob demanda via **LRCLIB**.
- **Integração completa com o GNOME**: controles de mídia MPRIS2 (painel superior e tela de bloqueio), reprodução em segundo plano opcional, notificações ao trocar de faixa, abertura direta de arquivos pelo gerenciador de arquivos e arrastar e soltar na janela.
- **Configurações pesquisáveis**: busca instantânea entre todas as opções de *Biblioteca* e *Áudio*.

---

## Capturas de Tela

| Início | Tocando Agora e Letras |
| :---: | :---: |
| ![Tela Início](docs/screenshots/01-home.png) | ![Tocando Agora](docs/screenshots/02-now-playing.png) |

| Detalhe do Álbum | Artistas |
| :---: | :---: |
| ![Detalhe do Álbum](docs/screenshots/03-album-detail.png) | ![Artistas](docs/screenshots/08-artists.png) |

| Configurações (Biblioteca) | Configurações (Áudio e Equalizador) |
| :---: | :---: |
| ![Configurações de Biblioteca](docs/screenshots/04-preferences.png) | ![Configurações de Áudio](docs/screenshots/05-audio-eq.png) |

| Playlists Inteligentes | Resumo de Audição |
| :---: | :---: |
| ![Playlists Inteligentes](docs/screenshots/06-smart-playlist.png) | ![Resumo de Audição](docs/screenshots/07-replay.png) |

---

## Instalação

Baixe o pacote correspondente à sua distribuição na página de [Releases](https://github.com/teteonauta/Rondino/releases):

### Flatpak (qualquer distribuição Linux)
```bash
flatpak install rondino-1.0.0-beta.1-x86_64.flatpak
flatpak run io.github.teteonauta.Rondino
```

### Fedora / distribuições RPM
```bash
sudo dnf install ./rondino-1.0.0~beta1-1.noarch.rpm
```

### Ubuntu / Debian / distribuições DEB
```bash
sudo apt install ./rondino_1.0.0~beta1-1_all.deb
```

### Executar a partir do código-fonte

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

Pressione `Ctrl + ?` dentro do aplicativo para abrir a janela nativa de atalhos.

| Atalho | Ação |
| :--- | :--- |
| `Espaço` | Reproduzir / Pausar |
| `Ctrl + →` / `Ctrl + ←` | Próxima faixa / Faixa anterior |
| `F11` | Entrar / sair da Tela Cheia em *Tocando Agora* |
| `Ctrl + F` | Buscar na biblioteca (ou nas Configurações) |
| `Ctrl + L` | Abrir / fechar Letras |
| `Ctrl + U` | Abrir / fechar fila *A Seguir* |
| `Ctrl + N` | Nova playlist |
| `Ctrl + ,` | Configurações |
| `Ctrl + ?` | Atalhos de teclado |
| `F5` / `Ctrl + R` | Atualizar biblioteca |
| `Ctrl + +` / `Ctrl + -` / `Ctrl + 0` | Ajustar tamanho das capas |
| `Ctrl + W` / `Ctrl + Q` | Fechar janela / Sair |

---

## Desenvolvimento e Testes

A suíte automatizada cobre motor de áudio, leitura de classificação de conteúdo, playlists inteligentes, escrita de tags, importação/exportação M3U, edição em lote e teste de estresse com bibliotecas de 20.000 faixas:

```bash
python3 -m unittest discover -s tests -v
```

Os scripts e manifestos de empacotamento (`.rpm`, `.deb` e `.flatpak`) estão organizados em [`packaging/`](packaging/).

---

## Licença

Distribuído sob a licença **GNU General Public License v3.0 ou posterior (GPL-3.0-or-later)**. Veja o arquivo [LICENSE](LICENSE) para mais detalhes.
