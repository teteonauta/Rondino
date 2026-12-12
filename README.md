<p align="center">
  <img src="data/icons/hicolor/128x128/apps/io.github.teteonauta.Rondino.png" alt="Ícone do Rondino" width="128" height="128" />
</p>

<h1 align="center">Rondino</h1>

<p align="center">
  Player de música local para GNOME, inspirado no Apple Music com o design do GNOME.
</p>

<p align="center">
  <code>Python 3</code> • <code>GTK 4</code> • <code>Libadwaita</code> • <code>GStreamer</code> • <code>GPL-3.0</code>
</p>

---

## Funcionalidades

- **Biblioteca local**: lê múltiplas pastas de música (`MP3`, `FLAC`, `OGG`, `Opus`, `M4A`, `WAV`, entre outros) e organiza a coleção por *Adicionadas Recentemente*, *Álbuns*, *Músicas*, *Artistas*, *Gêneros* e *Playlists*, com suporte a álbuns multi-disco e coletâneas.
- **Playlists Inteligentes**: cria playlists automáticas baseadas em regras (artista, título, álbum, gênero, compositor, ano, reproduções, duração, data de adição e favoritas), com ordenação e limite de faixas.
- **Capas automáticas**: gera capas para playlists e gêneros automaticamente a partir das cores das faixas ou da cor de destaque do sistema, permitindo também definir uma imagem personalizada.
- **Edição de metadados e artistas**: edita informações, letras e capa das faixas (com histórico de capas e contagem de reproduções), além de nome, foto e descrição de artistas.
- **Letras e fila de reprodução**: exibe letras sincronizadas (`.lrc`) ou em texto e permite gerenciar a fila *A Seguir* (*Reproduzir a Seguir* e *Reproduzir por Último*).
- **Integração com o GNOME**: controles de mídia no painel de notificações, tela de bloqueio e teclas multimídia (MPRIS2).
- **Preferências**: escolha das pastas da biblioteca, tela inicial ao abrir o aplicativo, exibição opcional de capas na lista de músicas e ordenação/tamanho de ícones por visualização.

---

## Capturas de Tela

| Adicionadas Recentemente | Álbuns |
| :---: | :---: |
| ![Adicionadas Recentemente](screenshots/01-recent.png) | ![Álbuns](screenshots/02-albums.png) |

| Detalhe do Álbum | Músicas |
| :---: | :---: |
| ![Detalhe do Álbum](screenshots/03-album-detail.png) | ![Músicas](screenshots/04-songs.png) |

| Artistas | Gêneros |
| :---: | :---: |
| ![Artistas](screenshots/05-artists.png) | ![Gêneros](screenshots/06-genres.png) |

| Todas as Playlists | Favoritas |
| :---: | :---: |
| ![Todas as Playlists](screenshots/07-playlists.png) | ![Favoritas](screenshots/08-playlist-detail.png) |

| Fila "A Seguir" | Nova Playlist Inteligente |
| :---: | :---: |
| ![Fila A Seguir](screenshots/09-queue-drawer.png) | ![Playlist Inteligente](screenshots/10-smart-playlist-dialog.png) |

---

## Requisitos e Execução

No Fedora Workstation, instale as dependências do sistema:

```bash
sudo dnf install python3-gobject python3-cairo python3-pillow gtk4 libadwaita \
  gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-ugly
```

Para executar localmente:

```bash
./run.sh
```

Ou diretamente via Python:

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
| `Ctrl + L` | Abrir / fechar Letras |
| `Ctrl + U` | Abrir / fechar fila A Seguir |
| `Ctrl + N` | Nova playlist |
| `Ctrl + ,` | Configurações |
| `F5` / `Ctrl + R` | Atualizar biblioteca |
| `Ctrl + +` / `Ctrl + -` / `Ctrl + 0` | Ajustar tamanho dos ícones |
| `Ctrl + Q` | Sair |

---

## Licença

Distribuído sob a licença **GNU General Public License v3.0 (GPL-3.0)**.

---

*Projeto vibecodado com **Antigravity** e **Gemini 4 Neon**.*
