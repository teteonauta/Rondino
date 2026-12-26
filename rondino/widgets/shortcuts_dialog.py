"""Native GNOME Keyboard Shortcuts dialog (Adw.ShortcutsDialog, Ctrl+?)."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk


def present_shortcuts_dialog(parent: Gtk.Window | None) -> None:
    """Present the native Libadwaita Keyboard Shortcuts dialog."""
    dlg = Adw.ShortcutsDialog()

    sections: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
        (
            "Reprodução",
            (
                ("Reproduzir / Pausar", "space"),
                ("Próxima faixa", "<Primary>Right"),
                ("Faixa anterior", "<Primary>Left"),
                ("Entrar / sair da Tela Cheia", "F11"),
            ),
        ),
        (
            "Navegação e Painéis",
            (
                ("Buscar na biblioteca", "<Primary>f"),
                ("Abrir / fechar Letras", "<Primary>l"),
                ("Abrir / fechar fila A Seguir", "<Primary>u"),
                ("Voltar / fechar tela atual", "Escape"),
                ("Aumentar tamanho das capas", "<Primary>plus"),
                ("Diminuir tamanho das capas", "<Primary>minus"),
                ("Tamanho padrão das capas", "<Primary>0"),
            ),
        ),
        (
            "Biblioteca e Playlists",
            (
                ("Nova playlist", "<Primary>n"),
                ("Atualizar biblioteca", "F5 <Primary>r"),
            ),
        ),
        (
            "Aplicativo",
            (
                ("Configurações", "<Primary>comma"),
                ("Atalhos de teclado", "<Primary>question"),
                ("Fechar janela", "<Primary>w"),
                ("Sair do Rondino", "<Primary>q"),
            ),
        ),
    )

    for sec_title, items in sections:
        sec = Adw.ShortcutsSection(title=sec_title)
        for title, accel in items:
            sec.add(Adw.ShortcutsItem(title=title, accelerator=accel))
        dlg.add(sec)

    dlg.present(parent)
