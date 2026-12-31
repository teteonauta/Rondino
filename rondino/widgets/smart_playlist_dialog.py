"""Native Libadwaita dialog for creating and editing iTunes-style Smart Playlists."""

from __future__ import annotations

from datetime import date
import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk

from rondino.artwork import load_square_image_texture
from rondino.cover_generator import (
    COVER_STYLE_IDS,
    COVER_STYLE_PRESETS,
    get_playlist_cover_manager,
    resolve_style_id,
)
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Playlist, Track
from rondino.smart_playlists import (
    AUDIO_QUALITY_CHOICES,
    OPERATORS_BY_TYPE,
    SMART_FIELDS,
    SMART_FIELD_TYPES,
    SMART_SORT_MODES,
    SmartPlaylistSpec,
    SmartRule,
    default_operator_for_field,
    evaluate_smart_playlist,
    parse_int_value,
)


class _RuleRowWidget(Gtk.ListBoxRow):
    """Single editable rule row: Field dropdown + Operator dropdown + typed Value input(s)."""

    def __init__(self, rule: SmartRule, on_changed, on_remove) -> None:
        super().__init__(activatable=False, selectable=False)
        self.add_css_class("smart-rule-row")
        self._on_changed = on_changed
        self._on_remove = on_remove
        self._updating = False

        self._field_ids = [fid for fid, _lbl, _ft in SMART_FIELDS]
        field_labels = [lbl for _fid, lbl, _ft in SMART_FIELDS]

        self._op_ids: list[str] = []

        outer = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=10,
            margin_bottom=10,
            margin_start=12,
            margin_end=10,
        )

        # Top row: Field selector + Operator selector + Remove button
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        self._field_dd = Gtk.DropDown.new_from_strings(field_labels)
        self._field_dd.set_hexpand(True)
        self._field_dd.connect("notify::selected", self._on_field_selected)
        top.append(self._field_dd)

        self._op_dd = Gtk.DropDown()
        self._op_dd.set_hexpand(True)
        self._op_dd.connect("notify::selected", self._on_op_selected)
        top.append(self._op_dd)

        rm_btn = Gtk.Button(
            icon_name="window-close-symbolic",
            tooltip_text=_("Remove rule"),
            valign=Gtk.Align.CENTER,
        )
        rm_btn.add_css_class("flat")
        rm_btn.add_css_class("circular")
        rm_btn.connect("clicked", lambda _b: self._on_remove(self))
        top.append(rm_btn)

        outer.append(top)

        # Bottom row: Dynamic typed value editor (Entry, SpinButton, or Between pair)
        self._value_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            valign=Gtk.Align.CENTER,
        )
        outer.append(self._value_box)
        self.set_child(outer)

        # Active value widgets (rebuilt whenever field type or operator changes)
        self._entry_a: Gtk.Entry | None = None
        self._entry_b: Gtk.Entry | None = None
        self._spin_a: Gtk.SpinButton | None = None
        self._spin_b: Gtk.SpinButton | None = None
        self._choice_dd: Gtk.DropDown | None = None
        self._choice_ids: list[str] = []

        self._load_rule(rule)

    def _load_rule(self, rule: SmartRule) -> None:
        self._updating = True
        try:
            f_idx = self._field_ids.index(rule.field) if rule.field in self._field_ids else 0
            self._field_dd.set_selected(f_idx)
            self._rebuild_operators(self._field_ids[f_idx], select_op=rule.operator)
            self._rebuild_value_widgets(
                self._field_ids[f_idx],
                self.current_operator(),
                val_a=rule.value,
                val_b=rule.value_end,
            )
        finally:
            self._updating = False

    def current_field(self) -> str:
        idx = self._field_dd.get_selected()
        if 0 <= idx < len(self._field_ids):
            return self._field_ids[idx]
        return self._field_ids[0]

    def current_operator(self) -> str:
        idx = self._op_dd.get_selected()
        if 0 <= idx < len(self._op_ids):
            return self._op_ids[idx]
        return default_operator_for_field(self.current_field())

    def _rebuild_operators(self, field_id: str, select_op: str = "") -> None:
        ftype = SMART_FIELD_TYPES.get(field_id, "text")
        ops = OPERATORS_BY_TYPE[ftype]
        self._op_ids = [op_id for op_id, _lbl in ops]
        model = Gtk.StringList.new([lbl for _op_id, lbl in ops])
        self._op_dd.set_model(model)
        op_idx = self._op_ids.index(select_op) if select_op in self._op_ids else 0
        self._op_dd.set_selected(op_idx)

    def _clear_value_box(self) -> None:
        self._entry_a = None
        self._entry_b = None
        self._spin_a = None
        self._spin_b = None
        self._choice_dd = None
        self._choice_ids = []
        child = self._value_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._value_box.remove(child)
            child = nxt

    def _rebuild_value_widgets(
        self, field_id: str, operator: str, val_a: object = "", val_b: object = ""
    ) -> None:
        self._clear_value_box()
        ftype = SMART_FIELD_TYPES.get(field_id, "text")

        if ftype == "bool":
            self._value_box.set_visible(False)
            return

        self._value_box.set_visible(True)

        if ftype == "quality":
            self._choice_ids = [qid for qid, _lbl in AUDIO_QUALITY_CHOICES]
            dd = Gtk.DropDown.new_from_strings([lbl for _qid, lbl in AUDIO_QUALITY_CHOICES])
            dd.set_hexpand(True)
            cur_val = str(val_a or "any_lossless").strip().lower()
            idx = self._choice_ids.index(cur_val) if cur_val in self._choice_ids else 0
            dd.set_selected(idx)
            dd.connect("notify::selected", self._emit_changed)
            self._value_box.append(dd)
            self._choice_dd = dd
            return

        if ftype == "text":
            entry = Gtk.Entry(
                text=str(val_a or ""),
                placeholder_text=self._placeholder_for_field(field_id),
                hexpand=True,
            )
            entry.connect("changed", self._emit_changed)
            self._value_box.append(entry)
            self._entry_a = entry
            return

        if ftype == "number":
            is_year = field_id == "year"
            is_rating = field_id == "rating"
            step = 1.0
            page = 10.0
            if is_year:
                lo, hi, default_a = 0, 2100, date.today().year
            elif is_rating:
                lo, hi, default_a = 0, 5, 4
                page = 1.0
            elif field_id == "bit_depth":
                lo, hi, default_a = 0, 64, 24
                page = 8.0
            elif field_id == "sample_rate":
                lo, hi, default_a = 0, 768000, 48000
                step = 1000.0
                page = 44100.0
            elif field_id == "skip_count":
                lo, hi, default_a = 0, 999999, 0
            else:
                lo, hi, default_a = 0, 999999, 1
            num_a = parse_int_value(val_a)
            spin_a = Gtk.SpinButton(
                adjustment=Gtk.Adjustment(
                    value=float(num_a if num_a is not None else default_a),
                    lower=float(lo),
                    upper=float(hi),
                    step_increment=step,
                    page_increment=page,
                ),
                numeric=True,
                hexpand=True,
            )
            spin_a.connect("value-changed", self._emit_changed)
            self._value_box.append(spin_a)
            self._spin_a = spin_a

            if operator == "between":
                and_lbl = Gtk.Label(label=_("and"))
                and_lbl.add_css_class("dim-label")
                self._value_box.append(and_lbl)

                num_b = parse_int_value(val_b)
                if is_year:
                    default_b = date.today().year
                elif is_rating:
                    default_b = 5
                elif field_id == "bit_depth":
                    default_b = 32
                elif field_id == "sample_rate":
                    default_b = 192000
                else:
                    default_b = max(default_a + 5, 10)
                spin_b = Gtk.SpinButton(
                    adjustment=Gtk.Adjustment(
                        value=float(num_b if num_b is not None else default_b),
                        lower=float(lo),
                        upper=float(hi),
                        step_increment=step,
                        page_increment=page,
                    ),
                    numeric=True,
                    hexpand=True,
                )
                spin_b.connect("value-changed", self._emit_changed)
                self._value_box.append(spin_b)
                self._spin_b = spin_b
            return

        if ftype == "duration":
            entry_a = Gtk.Entry(
                text=str(val_a if val_a != "" else "180"),
                placeholder_text=_("e.g. 180 or 3:00"),
                hexpand=True,
            )
            entry_a.connect("changed", self._emit_changed)
            self._value_box.append(entry_a)
            self._entry_a = entry_a

            if operator == "between":
                and_lbl = Gtk.Label(label=_("and"))
                and_lbl.add_css_class("dim-label")
                self._value_box.append(and_lbl)

                entry_b = Gtk.Entry(
                    text=str(val_b if val_b != "" else "300"),
                    placeholder_text=_("e.g. 300 or 5:00"),
                    hexpand=True,
                )
                entry_b.connect("changed", self._emit_changed)
                self._value_box.append(entry_b)
                self._entry_b = entry_b
            return

        if ftype == "date":
            if operator in ("in_last_days", "not_in_last_days"):
                days = parse_int_value(val_a)
                spin = Gtk.SpinButton(
                    adjustment=Gtk.Adjustment(
                        value=float(days if (days is not None and days >= 0) else 30),
                        lower=0.0,
                        upper=36500.0,
                        step_increment=1.0,
                        page_increment=7.0,
                    ),
                    numeric=True,
                    hexpand=True,
                )
                spin.connect("value-changed", self._emit_changed)
                self._value_box.append(spin)
                self._spin_a = spin

                unit_lbl = Gtk.Label(label=_("days"))
                unit_lbl.add_css_class("dim-label")
                self._value_box.append(unit_lbl)
            else:
                today_str = date.today().strftime("%Y-%m-%d")
                text_val = str(val_a or "")
                if text_val.isdigit():
                    text_val = today_str
                entry = Gtk.Entry(
                    text=text_val or today_str,
                    placeholder_text=_("YYYY-MM-DD or DD/MM/YYYY"),
                    hexpand=True,
                )
                entry.connect("changed", self._emit_changed)
                self._value_box.append(entry)
                self._entry_a = entry

    @staticmethod
    def _placeholder_for_field(field_id: str) -> str:
        placeholders = {
            "artist": _("e.g. Labrinth, Queen…"),
            "title": _("e.g. Acoustic, Live…"),
            "album": _("e.g. Greatest Hits…"),
            "genre": _("e.g. Rock, Pop, Jazz…"),
            "composer": _("Composer name…"),
            "audio_codec": _("e.g. FLAC, ALAC, WAV, MP3…"),
        }
        return placeholders.get(field_id, _("Value…"))

    def _on_field_selected(self, *_args: object) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            fid = self.current_field()
            self._rebuild_operators(fid)
            self._rebuild_value_widgets(fid, self.current_operator())
        finally:
            self._updating = False
        self._on_changed()

    def _on_op_selected(self, *_args: object) -> None:
        if self._updating:
            return
        self._updating = True
        try:
            prev_rule = self.to_rule()
            self._rebuild_value_widgets(
                prev_rule.field,
                self.current_operator(),
                val_a=prev_rule.value,
                val_b=prev_rule.value_end,
            )
        finally:
            self._updating = False
        self._on_changed()

    def _emit_changed(self, *_args: object) -> None:
        if not self._updating:
            self._on_changed()

    def to_rule(self) -> SmartRule:
        fid = self.current_field()
        op = self.current_operator()
        ftype = SMART_FIELD_TYPES.get(fid, "text")
        if ftype == "bool":
            return SmartRule(field=fid, operator=op, value=True)
        if ftype == "quality" and self._choice_dd is not None:
            idx = self._choice_dd.get_selected()
            choice = self._choice_ids[idx] if 0 <= idx < len(self._choice_ids) else "any_lossless"
            return SmartRule(field=fid, operator=op, value=choice)
        if self._spin_a is not None:
            val_a: object = self._spin_a.get_value_as_int()
            val_b: object = self._spin_b.get_value_as_int() if self._spin_b is not None else ""
            return SmartRule(field=fid, operator=op, value=val_a, value_end=val_b)
        val_a = self._entry_a.get_text().strip() if self._entry_a is not None else ""
        val_b = self._entry_b.get_text().strip() if self._entry_b is not None else ""
        return SmartRule(field=fid, operator=op, value=val_a, value_end=val_b)


class SmartPlaylistDialog(Adw.Dialog):
    """GNOME HIG dialog to create or edit a Smart Playlist with live match preview."""

    def __init__(
        self,
        parent: Gtk.Window,
        library: LibraryManager,
        playlist: Playlist | None,
        on_save,
        on_delete=None,
    ) -> None:
        is_edit = playlist is not None
        super().__init__(
            title=_("Edit Smart Playlist") if is_edit else _("New Smart Playlist"),
            content_width=560,
            content_height=660,
        )
        self._parent = parent
        self._library = library
        self._playlist = playlist
        self._on_save = on_save
        self._on_delete = on_delete
        self._cover_manager = get_playlist_cover_manager()
        self._preview_debounce_id: int = 0
        self._rule_rows: list[_RuleRowWidget] = []
        self._matched_tracks: list[Track] = []

        initial_spec = (
            playlist.smart_spec.clone()
            if (playlist is not None and isinstance(playlist.smart_spec, SmartPlaylistSpec))
            else SmartPlaylistSpec(
                match_mode="all",
                rules=[SmartRule(field="genre", operator="contains", value="")],
                sort_by="recent",
                limit=None,
            )
        )

        self._selected_style_id: str = (
            resolve_style_id(playlist) if playlist is not None else COVER_STYLE_IDS[0]
        )
        self._selected_cover_path: str = (
            playlist.cover_path if playlist is not None else ""
        )
        self._style_buttons: dict[str, tuple[Gtk.Button, Gtk.Image]] = {}

        toolbar_view = Adw.ToolbarView()

        # HeaderBar: Cancelar (start) + Criar/Salvar (end)
        header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )
        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        self._save_btn = Gtk.Button(label=_("Save") if is_edit else _("Create"))
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(self._save_btn)
        toolbar_view.add_top_bar(header)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        clamp = Adw.Clamp(
            maximum_size=520,
            margin_top=16,
            margin_bottom=20,
            margin_start=18,
            margin_end=18,
        )

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        # --- Compact Cover preview + 4 dynamic style presets ---
        cover_section = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=16,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        preview_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        preview_frame.add_css_class("detail-cover-frame")
        preview_frame.set_size_request(104, 104)
        self._preview_img = Gtk.Image(pixel_size=104)
        preview_frame.append(self._preview_img)
        cover_section.append(preview_frame)

        cover_controls = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            valign=Gtk.Align.CENTER,
        )
        styles_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for style_id, style_name in COVER_STYLE_PRESETS:
            btn = Gtk.Button(tooltip_text=style_name)
            btn.add_css_class("flat")
            btn.add_css_class("cover-swatch-btn")
            swatch_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
            swatch_frame.add_css_class("cover-swatch-frame")
            swatch_frame.set_size_request(44, 44)
            img = Gtk.Image(pixel_size=44)
            swatch_frame.append(img)
            btn.set_child(swatch_frame)
            btn.connect("clicked", self._on_style_clicked, style_id)
            self._style_buttons[style_id] = (btn, img)
            styles_box.append(btn)
        cover_controls.append(styles_box)

        img_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pick_btn = Gtk.Button()
        pick_btn.add_css_class("pill")
        pick_btn.set_child(
            Adw.ButtonContent(icon_name="insert-image-symbolic", label=_("Choose Image…"))
        )
        pick_btn.connect("clicked", self._on_choose_image_clicked)
        img_btns.append(pick_btn)

        self._reset_cover_btn = Gtk.Button(label=_("Remove Photo"))
        self._reset_cover_btn.add_css_class("pill")
        self._reset_cover_btn.connect("clicked", self._on_reset_custom_image)
        img_btns.append(self._reset_cover_btn)
        cover_controls.append(img_btns)
        cover_section.append(cover_controls)
        body.append(cover_section)

        # --- Group 1: General Details ---
        general_group = Adw.PreferencesGroup(title=_("Details"))

        self._name_row = Adw.EntryRow(title=_("Name"))
        if playlist is not None:
            self._name_row.set_text(playlist.name)
        self._name_row.connect("changed", self._on_name_changed)
        self._name_row.connect("entry-activated", self._on_save_clicked)
        general_group.add(self._name_row)

        self._desc_row = Adw.EntryRow(title=_("Description (optional)"))
        if playlist is not None:
            self._desc_row.set_text(playlist.description)
        self._desc_row.connect("entry-activated", self._on_save_clicked)
        general_group.add(self._desc_row)

        self._match_row = Adw.ComboRow(
            title=_("Match"),
            subtitle=_("Require all rules or just one"),
            model=Gtk.StringList.new([_("All rules"), _("Any rule")]),
        )
        self._match_row.set_selected(0 if initial_spec.match_mode == "all" else 1)
        self._match_row.connect("notify::selected", lambda *_a: self._schedule_live_update())
        general_group.add(self._match_row)

        body.append(general_group)

        # --- Group 2: Rules Builder ---
        add_rule_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        add_rule_btn.add_css_class("flat")
        add_rule_btn.set_child(
            Adw.ButtonContent(icon_name="list-add-symbolic", label=_("Add Rule"))
        )
        add_rule_btn.connect("clicked", self._on_add_rule_clicked)

        rules_group = Adw.PreferencesGroup(
            title=_("Rules"),
            header_suffix=add_rule_btn,
        )

        self._rules_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._rules_list.add_css_class("boxed-list")

        self._no_rules_row = Gtk.ListBoxRow(activatable=False, selectable=False)
        no_rules_lbl = Gtk.Label(
            label=_("No rules set — all tracks in your library will be included."),
            wrap=True,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )
        no_rules_lbl.add_css_class("caption")
        no_rules_lbl.add_css_class("dim-label")
        self._no_rules_row.set_child(no_rules_lbl)
        self._rules_list.append(self._no_rules_row)

        rules_group.add(self._rules_list)
        body.append(rules_group)

        for rule in initial_spec.rules:
            self._append_rule_row(rule)
        self._sync_no_rules_placeholder()

        # --- Group 3: Sorting & Limit ---
        options_group = Adw.PreferencesGroup(title=_("Sorting and Limit"))

        self._sort_ids = [sid for sid, _lbl in SMART_SORT_MODES]
        self._sort_row = Adw.ComboRow(
            title=_("Sort By"),
            model=Gtk.StringList.new([lbl for _sid, lbl in SMART_SORT_MODES]),
        )
        sort_idx = (
            self._sort_ids.index(initial_spec.sort_by)
            if initial_spec.sort_by in self._sort_ids
            else 0
        )
        self._sort_row.set_selected(sort_idx)
        self._sort_row.connect("notify::selected", lambda *_a: self._schedule_live_update())
        options_group.add(self._sort_row)

        self._limit_switch = Adw.SwitchRow(
            title=_("Limit Track Count"),
            active=initial_spec.limit is not None,
        )
        self._limit_switch.connect("notify::active", self._on_limit_toggled)
        options_group.add(self._limit_switch)

        self._limit_spin = Adw.SpinRow(
            title=_("Maximum Tracks"),
            adjustment=Gtk.Adjustment(
                value=float(initial_spec.limit if initial_spec.limit is not None else 25),
                lower=1.0,
                upper=10000.0,
                step_increment=1.0,
                page_increment=10.0,
            ),
            numeric=True,
            visible=initial_spec.limit is not None,
        )
        self._limit_spin.connect("notify::value", lambda *_a: self._schedule_live_update())
        options_group.add(self._limit_spin)

        body.append(options_group)

        # --- Live Match Counter ---
        match_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.CENTER,
        )
        match_icon = Gtk.Image.new_from_icon_name("emblem-system-symbolic")
        match_icon.set_pixel_size(16)
        match_icon.add_css_class("dim-label")
        self._match_count_lbl = Gtk.Label()
        self._match_count_lbl.add_css_class("caption")
        self._match_count_lbl.add_css_class("dim-label")
        match_box.append(match_icon)
        match_box.append(self._match_count_lbl)
        body.append(match_box)

        # --- Optional Delete button in Edit mode ---
        if playlist is not None and on_delete is not None:
            delete_btn = Gtk.Button(label=_("Delete Playlist"), halign=Gtk.Align.CENTER)
            delete_btn.add_css_class("pill")
            delete_btn.add_css_class("destructive-action")
            delete_btn.connect("clicked", self._on_delete_clicked)
            body.append(delete_btn)

        clamp.set_child(body)
        scroll.set_child(clamp)
        toolbar_view.set_content(scroll)
        self.set_child(toolbar_view)

        self.connect("closed", lambda *_a: self._cancel_preview_debounce())
        self._evaluate_live_preview()
        self._refresh_style_swatches()
        self._refresh_cover_preview()
        self._update_save_sensitivity()

    # ------------------------------------------------------------------
    # Rule Row Management
    # ------------------------------------------------------------------

    def _append_rule_row(self, rule: SmartRule) -> None:
        row = _RuleRowWidget(
            rule=rule,
            on_changed=self._schedule_live_update,
            on_remove=self._on_remove_rule_row,
        )
        self._rule_rows.append(row)
        self._rules_list.append(row)

    def _sync_no_rules_placeholder(self) -> None:
        self._no_rules_row.set_visible(len(self._rule_rows) == 0)

    def _on_add_rule_clicked(self, _btn: Gtk.Button) -> None:
        self._append_rule_row(SmartRule(field="artist", operator="contains", value=""))
        self._sync_no_rules_placeholder()
        self._schedule_live_update()

    def _on_remove_rule_row(self, row: _RuleRowWidget) -> None:
        if row in self._rule_rows:
            self._rule_rows.remove(row)
            self._rules_list.remove(row)
            self._sync_no_rules_placeholder()
            self._schedule_live_update()

    def _on_limit_toggled(self, *_args: object) -> None:
        self._limit_spin.set_visible(self._limit_switch.get_active())
        self._schedule_live_update()

    # ------------------------------------------------------------------
    # Spec Construction & Live Preview
    # ------------------------------------------------------------------

    def build_spec(self) -> SmartPlaylistSpec:
        match_mode = "all" if self._match_row.get_selected() == 0 else "any"
        rules = [row.to_rule() for row in self._rule_rows]
        sort_idx = self._sort_row.get_selected()
        sort_by = self._sort_ids[sort_idx] if 0 <= sort_idx < len(self._sort_ids) else "recent"
        limit = (
            max(1, int(round(self._limit_spin.get_value())))
            if self._limit_switch.get_active()
            else None
        )
        return SmartPlaylistSpec(
            match_mode=match_mode,
            rules=rules,
            sort_by=sort_by,
            limit=limit,
        )

    def _current_title(self) -> str:
        text = self._name_row.get_text().strip()
        if text:
            return text
        if self._playlist is not None:
            return self._playlist.name
        return _("Smart Playlist")

    def _evaluate_live_preview(self) -> None:
        spec = self.build_spec()
        seed = self._playlist.playlist_id if self._playlist is not None else "preview-smart"
        self._matched_tracks = evaluate_smart_playlist(
            spec, self._library.tracks, seed_key=seed
        )
        count = len(self._matched_tracks)
        if count == 0:
            self._match_count_lbl.set_label(
                _("No library tracks match the current rules")
            )
        else:
            self._match_count_lbl.set_label(
                n_(
                    "{count} track matches the current rules",
                    "{count} tracks match the current rules",
                    count,
                ).format(count=count)
            )

    def _schedule_live_update(self) -> None:
        if self._preview_debounce_id != 0:
            GLib.source_remove(self._preview_debounce_id)
        self._preview_debounce_id = GLib.timeout_add(140, self._on_debounced_update)

    def _on_debounced_update(self) -> bool:
        self._preview_debounce_id = 0
        self._evaluate_live_preview()
        self._refresh_style_swatches()
        if not self._selected_cover_path:
            self._refresh_cover_preview()
        return False

    def _refresh_style_swatches(self) -> None:
        title = self._current_title()
        tracks = self._matched_tracks[:4]
        for style_id, (_btn, img) in self._style_buttons.items():
            tex = self._cover_manager.render_style_preview_sync(
                title=title,
                style_id=style_id,
                tracks=tracks,
                size=88,
            )
            img.set_from_paintable(tex)

    def _refresh_cover_preview(self) -> None:
        if self._selected_cover_path:
            tex = load_square_image_texture(self._selected_cover_path, size=208)
        else:
            tex = None

        if tex is None:
            tex = self._cover_manager.render_style_preview_sync(
                title=self._current_title(),
                style_id=self._selected_style_id,
                tracks=self._matched_tracks[:4],
                size=208,
            )

        self._preview_img.set_from_paintable(tex)
        self._reset_cover_btn.set_visible(bool(self._selected_cover_path))

        for style_id, (btn, _img) in self._style_buttons.items():
            if not self._selected_cover_path and style_id == self._selected_style_id:
                btn.add_css_class("selected-swatch")
            else:
                btn.remove_css_class("selected-swatch")

    def _update_save_sensitivity(self) -> None:
        self._save_btn.set_sensitive(bool(self._name_row.get_text().strip()))

    def _on_name_changed(self, _row: Adw.EntryRow) -> None:
        self._update_save_sensitivity()
        self._schedule_live_update()

    def _on_style_clicked(self, _btn: Gtk.Button, style_id: str) -> None:
        self._selected_cover_path = ""
        self._selected_style_id = style_id
        self._refresh_cover_preview()

    def _on_reset_custom_image(self, _btn: Gtk.Button) -> None:
        self._selected_cover_path = ""
        self._refresh_cover_preview()

    def _on_choose_image_clicked(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title=_("Choose Smart Playlist Cover"))
        img_filter = Gtk.FileFilter()
        img_filter.set_name(_("Images (PNG, JPEG, WebP, SVG)"))
        for mime in ("image/png", "image/jpeg", "image/webp", "image/svg+xml"):
            img_filter.add_mime_type(mime)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(img_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(img_filter)
        dialog.open(self._parent, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        if gfile is not None and gfile.get_path():
            self._selected_cover_path = gfile.get_path()
            self._refresh_cover_preview()

    def _cancel_preview_debounce(self) -> None:
        if self._preview_debounce_id != 0:
            GLib.source_remove(self._preview_debounce_id)
            self._preview_debounce_id = 0

    def _on_save_clicked(self, *_args: object) -> None:
        name = self._name_row.get_text().strip()
        if not name:
            return
        self._cancel_preview_debounce()
        spec = self.build_spec()
        desc = self._desc_row.get_text().strip()
        self._on_save(name, spec, desc, self._selected_style_id, self._selected_cover_path)
        self.close()

    def _on_delete_clicked(self, _btn: Gtk.Button) -> None:
        self._cancel_preview_debounce()
        pl = self._playlist
        cb = self._on_delete
        self.close()
        if pl is not None and cb is not None:
            cb(pl)
