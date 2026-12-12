<p align="center">
  <img src="data/icons/hicolor/128x128/apps/io.github.teteonauta.Rondino.png" alt="Ícone do Rondino" width="128" height="128" />
</p>

<h1 align="center">Rondino</h1>

<p align="center">
  <strong>Player de música local moderno e nativo para GNOME, construído com Python 3, GTK 4, Libadwaita e GStreamer.</strong><br/>
  Inspirado na clareza do iTunes / Apple Music e desenhado seguindo rigorosamente as <em>GNOME Human Interface Guidelines (HIG)</em>.
</p>

<p align="center">
  <code>io.github.teteonauta.Rondino</code> • Python 3 • GTK 4 • Libadwaita • GStreamer • PyCairo • MPRIS2 • GPL-3.0
</p>

---

## Visão Geral

O **Rondino** organiza e reproduz sua coleção local de músicas no Linux/GNOME com foco em fluidez, design limpo e recursos avançados para bibliotecas grandes — incluindo **Playlists Inteligentes**, **capas dinâmicas geradas automaticamente**, **letras sincronizadas**, **editor de metadados com histórico de capas** e **integração nativa com o painel de notificações do GNOME (MPRIS2)**.

---

## Principais Recursos

### Biblioteca e Organização
- **Varredura local inteligente**: lê pastas de música configuráveis (por padrão `~/Músicas` via XDG) com suporte a `MP3`, `FLAC`, `OGG`, `Opus`, `M4A`, `AAC`, `WAV`, `AIFF`, `WMA`, `WV` e `APE`.
- **Índice persistente e atualização em segundo plano**: inicialização instantânea a partir de `~/.cache/rondino/library_index.json` com varredura incremental paralela em segundo plano (só analisa arquivos novos ou modificados via `GstPbutils.Discoverer`).
- **6 visualizações nativas**:
  - **Adicionadas Recentemente**: últimos álbuns adicionados à biblioteca.
  - **Álbuns**: grade harmônica de tamanho fixo (sem flicker ao redimensionar) com ordenação por *Nome*, *Artista*, *Gênero* e *Ano*.
  - **Músicas**: lista no estilo GNOME Files (Nautilus) com recolhimento responsivo de colunas para priorizar o título da faixa em janelas menores e ordenação por *Título (A–Z / Z–A)*, *Artista*, *Álbum*, *Duração* e *Adicionadas Recentemente*.
  - **Artistas**: painel adaptativo em duas colunas com álbuns separados por seção e edição de perfil do artista (nome, foto e descrição).
  - **Gêneros**: painel adaptativo com capas dinâmicas geradas automaticamente para cada gênero.
  - **Playlists**: visão geral de todas as playlists, detalhe editável e ordenação própria (*Ordem da Playlist* + demais critérios).
- **Suporte a múltiplos discos e coletâneas**: reconhece `album_artist`, `disc_number` e tags de coletânea, separando automaticamente `Disco 1`, `Disco 2`, etc.
- **Barra lateral reorganizável**: reordene os itens da seção **Biblioteca** por arrastar e soltar (Drag & Drop) ou menu de contexto.

### Playlists Inteligentes (Smart Playlists)
- Crie playlists automáticas baseadas em regras no estilo **iTunes Smart Playlists**:
  - Modo de correspondência: **Todas as regras (E)** ou **Qualquer regra (OU)**.
  - Campos suportados: **Texto** (*Artista, Título, Álbum, Gênero, Compositor* com comparação tolerante a acentos), **Numéricos** (*Ano, Reproduções* inclusive intervalo *"está entre"*), **Duração** (em segundos ou `mm:ss`), **Data de Adição** (*nos últimos N dias*, *há mais de N dias*, *antes/depois de uma data*) e **Favorita**.
  - **Ordenação configurável** (12 modos, incluindo *Mais Tocadas*, *Menos Tocadas*, *Adicionadas Recentemente*, *Ano* e *Aleatório*) e **limite máximo de faixas** opcional.
  - **Reatividade em tempo real**: as playlists inteligentes são recalculadas automaticamente quando a biblioteca é atualizada, metadados são editados, favoritos mudam ou novas reproduções são contabilizadas — e suas definições são salvas em `~/.config/rondino/playlists.json`.

### Capas Dinâmicas Estilo Apple Music & Cruzeiro do Sul
- Módulo dedicado em Cairo + PangoCairo (`rondino/cover_generator.py`) que gera capas quadradas `600×600` com cache assíncrono em disco:
  - Extração inteligente de paleta (2 a 4 cores dominantes vibrantes) a partir das primeiras 4 faixas da playlist.
  - **4 estilos editoriais selecionáveis** (*Ondas Suaves*, *Esferas Difusas*, *Blocos Geométricos* e *Degradê Editorial*) com contraste garantido por luminância WCAG e suporte a imagem personalizada.
  - **Arte exclusiva de Favoritas**: composição fluida com a constelação do **Cruzeiro do Sul** que reage automaticamente à cor de destaque atual do sistema GNOME/Libadwaita (`Adw.StyleManager`).

### Reprodução, Letras, Fila e GNOME MPRIS2
- **Motor GStreamer (`playbin`)** com `fakesink` de vídeo, modos **Aleatório**, **Repetir (desativado / tudo / faixa)**, **Reproduzir a Seguir**, **Reproduzir por Último** e barra de progresso *scrub-on-release* (só aplica o seek ao soltar o controle).
- **Barra flutuante inferior** alinhada às GNOME HIG, com layout adaptativo compacto para janelas estreitas e controle de volume discreto.
- **Letras sincronizadas e em texto**: lê arquivos `.lrc` / `.txt` ao lado do áudio ou tags embutidas, com destaque animado da linha ativa (estilo Apple Music) e clique para pular para o trecho.
- **Fila "A Seguir" virtualizada (`Gtk.ListView`)**: gerencie filas com centenas ou milhares de músicas sem travamentos.
- **Integração nativa MPRIS2 (`org.mpris.MediaPlayer2.io.github.teteonauta.Rondino`)**: exibe capa, título, artista e controles no painel de notificações e na tela de bloqueio do GNOME, além de responder às teclas multimídia do teclado.

### Metadados, Personalização e Desempenho
- **Editor de informações da faixa**: edite título, artista, artista do álbum, álbum, compositor, gênero, ano, faixa, disco, coletânea, letras e capa — com **histórico persistente de capas** por faixa/álbum e **contador de reproduções**.
- **Configurações nativas (`Adw.PreferencesDialog`)**:
  - Gerencie múltiplas pastas de música.
  - Escolha a **tela inicial** ao abrir o aplicativo (padrão: *Adicionadas Recentemente*).
  - Alterne entre exibir **miniaturas de capa** ou **numeração das faixas** nas listas de músicas.
  - Zoom independente (`Pequeno`, `Médio`, `Grande`) salvo individualmente para cada visualização.
- **Otimizado para bibliotecas grandes**: carregamento preguiçoso de abas, lotes progressivos em baixa prioridade, cache de miniaturas em disco (`~/.cache/rondino/thumbs/`) com decodificação assíncrona limitada em memória RAM.

---

## Capturas de Tela

| Adicionadas Recentemente | Álbuns (Grade Harmônica) |
| :---: | :---: |
| ![Adicionadas Recentemente](screenshots/01-recent.png) | ![Álbuns](screenshots/02-albums.png) |

| Detalhe do Álbum | Lista de Músicas (Estilo Nautilus) |
| :---: | :---: |
| ![Detalhe do Álbum](screenshots/03-album-detail.png) | ![Músicas](screenshots/04-songs.png) |

| Artistas | Gêneros (Capas Dinâmicas) |
| :---: | :---: |
| ![Artistas](screenshots/05-artists.png) | ![Gêneros](screenshots/06-genres.png) |

| Todas as Playlists | Playlist Favoritas (Cruzeiro do Sul) |
| :---: | :---: |
| ![Todas as Playlists](screenshots/07-playlists.png) | ![Favoritas](screenshots/08-playlist-detail.png) |

| Fila "A Seguir" | Nova Playlist Inteligente |
| :---: | :---: |
| ![Fila A Seguir](screenshots/09-queue-drawer.png) | ![Playlist Inteligente](screenshots/10-smart-playlist-dialog.png) |

---

## Requisitos e Execução (Fedora / GNOME)

### Dependências do sistema
No Fedora Workstation (40+), instale as dependências nativas:

```bash
sudo dnf install python3-gobject python3-cairo python3-pillow gtk4 libadwaita \
  gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-ugly
```

### Executar localmente
```bash
./run.sh
```

Ou diretamente via módulo Python:
```bash
python3 -m rondino
```

---

## Atalhos de Teclado

| Atalho | Ação |
| :--- | :--- |
| `Espaço` | Reproduzir / Pausar |
| `Ctrl + →` / `Ctrl + ←` | Próxima faixa / Faixa anterior |
| `Ctrl + F` | Buscar na biblioteca |
| `Ctrl + L` | Abrir / fechar painel de Letras |
| `Ctrl + U` | Abrir / fechar fila A Seguir |
| `Ctrl + N` | Criar nova playlist |
| `Ctrl + ,` | Abrir Configurações |
| `F5` / `Ctrl + R` | Atualizar biblioteca |
| `Ctrl + +` / `Ctrl + -` / `Ctrl + 0` | Aumentar / diminuir / resetar tamanho dos ícones |
| `Esc` | Fechar gaveta lateral (Letras / A Seguir) |
| `Ctrl + Q` | Sair do Rondino |

---

## Estrutura do Projeto

```text
.
├── run.sh                              # Script simples de execução local
├── README.md                           # Documentação do projeto
├── data/
│   ├── style.css                       # Estilos GTK 4 / Libadwaita (Claro & Escuro)
│   └── icons/hicolor/                  # Ícones oficiais do Rondino (PNG + simbólicos)
├── screenshots/                        # Capturas de tela da interface
└── rondino/
    ├── __init__.py                     # Metadados (APP_ID, APP_NAME, VERSION)
    ├── __main__.py                     # Ponto de entrada (`python3 -m rondino`)
    ├── application.py                  # Adw.Application (CSS, ícones, ações, Sobre)
    ├── window.py                       # Janela principal, breakpoints e navegação
    ├── library.py                      # Gerenciador central da biblioteca e persistência
    ├── scanner.py                      # Scanner GStreamer com índice em disco e pool paralelo
    ├── models.py                       # Modelos GObject (Track, Album, Playlist)
    ├── smart_playlists.py              # Regras serializáveis e avaliador reativo
    ├── player.py                       # Engine GStreamer (fila, shuffle, repeat, scrub)
    ├── mpris.py                        # Serviço D-Bus MPRIS2 para o GNOME Shell
    ├── artwork.py                      # Cache LRU de texturas e miniaturas assíncronas
    ├── cover_generator.py              # Gerador Cairo/PangoCairo (Apple Music & Cruzeiro do Sul)
    ├── preferences.py                  # Persistência de preferências do usuário
    └── widgets/
        ├── albums_view.py              # Grade de álbuns + detalhe (multi-disco & menu '+')
        ├── artist_dialog.py            # Editor de perfil do artista
        ├── artists_view.py             # Diretório adaptativo de artistas
        ├── context_menu.py             # Menus de contexto sem recorte
        ├── floating_player.py          # Barra de reprodução flutuante inferior
        ├── genres_view.py              # Diretório adaptativo de gêneros
        ├── harmonic_grid.py            # LayoutManager síncrono para grades harmônicas
        ├── lyrics_view.py              # Painel animado de letras sincronizadas e texto
        ├── playlist_dialog.py          # Editor de playlists manuais
        ├── playlists_view.py           # Visão geral e detalhe de playlists
        ├── preferences_dialog.py       # Diálogo nativo de Configurações
        ├── queue_view.py               # Painel virtualizado da fila "A Seguir"
        ├── sidebar.py                  # Barra lateral reorganizável
        ├── smart_playlist_dialog.py    # Construtor visual de Playlists Inteligentes
        ├── songs_view.py               # Lista estilo Nautilus com colunas responsivas
        └── track_info_dialog.py        # Editor completo de metadados e histórico de capas
```

---

## Licença

Distribuído sob a licença **GNU General Public License v3.0 (GPL-3.0)**.
