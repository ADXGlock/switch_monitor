#!/usr/bin/env python3
import argparse
import copy
import csv
import json
import os
import shutil
import sys
from datetime import datetime, timedelta

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "PySide6 is required for the GUI. Install with: pip install PySide6"
    ) from exc

import monitor


STATUS_COLORS = {
    "up": "#1c9b66",
    "down": "#d04a43",
    "unknown": "#c8912b",
}


def format_dt(value):
    if not value:
        return "--"
    return value.strftime("%Y-%m-%d %H:%M:%S")


def format_time(value):
    if not value:
        return "--"
    return value.strftime("%H:%M:%S")


def apply_status_glow(widget, status, blur_radius=16, strength=90):
    color = QtGui.QColor(STATUS_COLORS.get(status, STATUS_COLORS["unknown"]))
    color.setAlpha(strength)
    effect = QtWidgets.QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur_radius)
    effect.setOffset(0, 0)
    effect.setColor(color)
    widget.setGraphicsEffect(effect)


class ToggleSwitch(QtWidgets.QCheckBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(42, 22)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        rect = QtCore.QRectF(0, 0, self.width(), self.height())
        radius = rect.height() / 2

        if self.isChecked():
            bg_color = QtGui.QColor("#1c9b66")
            knob_color = QtGui.QColor("#e2e8f0")
        else:
            bg_color = QtGui.QColor("#2a3741")
            knob_color = QtGui.QColor("#b0bac4")

        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(bg_color)
        painter.drawRoundedRect(rect, radius, radius)

        knob_size = rect.height() - 4
        knob_y = 2
        knob_x = rect.width() - knob_size - 2 if self.isChecked() else 2
        painter.setBrush(knob_color)
        painter.drawEllipse(QtCore.QRectF(knob_x, knob_y, knob_size, knob_size))

class SwitchCard(QtWidgets.QFrame):
    def __init__(self, switch, parent=None):
        super().__init__(parent)
        self.switch = switch
        self.setObjectName("SwitchCard")
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Maximum,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.setMinimumWidth(190)
        self.setMaximumWidth(230)

        self.name_label = QtWidgets.QLabel(switch.name)
        self.name_label.setObjectName("CardName")
        self.ip_label = QtWidgets.QLabel(switch.ip)
        self.ip_label.setObjectName("CardIp")

        identity = QtWidgets.QVBoxLayout()
        identity.setSpacing(2)
        identity.addWidget(self.name_label)
        identity.addWidget(self.ip_label)

        self.status_pill = QtWidgets.QLabel("UNKNOWN")
        self.status_pill.setObjectName("StatusPill")
        self.status_pill.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignTop
        )

        top = QtWidgets.QHBoxLayout()
        top.addLayout(identity, stretch=1)
        top.addWidget(self.status_pill)

        self.ports = []
        self.ports_widget = QtWidgets.QWidget()
        ports_layout = QtWidgets.QHBoxLayout(self.ports_widget)
        ports_layout.setContentsMargins(0, 0, 0, 0)
        ports_layout.setSpacing(2)
        for _ in range(8):
            port = QtWidgets.QFrame()
            port.setObjectName("Port")
            port.setFixedHeight(5)
            port.setFixedWidth(8)
            ports_layout.addWidget(port)
            self.ports.append(port)

        self.change_value = QtWidgets.QLabel("--")
        self.change_value.setObjectName("MetaValue")

        change_block = QtWidgets.QVBoxLayout()
        change_label = QtWidgets.QLabel("Last change")
        change_label.setObjectName("MetaLabel")
        change_block.addWidget(change_label)
        change_block.addWidget(self.change_value)

        self.meta_widget = QtWidgets.QWidget()
        meta_row = QtWidgets.QHBoxLayout(self.meta_widget)
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.addLayout(change_block)

        self.main_layout = QtWidgets.QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(6)
        self.main_layout.addLayout(top)
        self.main_layout.addWidget(self.ports_widget)
        self.main_layout.addWidget(self.meta_widget)

        self.update_status("unknown", None, None)
        self.meta_widget.setVisible(False)

    def update_status(self, status, last_checked, last_change):
        status_label = status.upper()
        self.status_pill.setText(status_label)
        self.change_value.setText(format_dt(last_change))

        self.setProperty("status", status)
        self.status_pill.setProperty("status", status)
        self._update_ports(status)
        apply_status_glow(self, status, blur_radius=18, strength=110)
        self.style().unpolish(self)
        self.style().polish(self)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)

    def _update_ports(self, status):
        color = QtGui.QColor(STATUS_COLORS.get(status, STATUS_COLORS["unknown"]))
        port_style = (
            f"background-color: rgba({color.red()}, {color.green()}, {color.blue()}, 0.22);"
            " border-radius: 3px;"
        )
        for port in self.ports:
            port.setStyleSheet(port_style)

    def set_compact(self, compact):
        self.ports_widget.setVisible(not compact)
        self.meta_widget.setVisible(not compact)
        self.main_layout.setSpacing(6 if compact else 10)
        self.setProperty("compact", "true" if compact else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)


class SwitchGrid(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cards = []
        self.compact = False
        self.last_columns = None
        self.layout = QtWidgets.QGridLayout(self)
        self.layout.setSpacing(10)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop
        )

    def set_cards(self, cards):
        for card in self.cards:
            self.layout.removeWidget(card)
            card.setParent(None)
        self.cards = list(cards)
        self.relayout()

    def relayout(self):
        columns = self.column_count()
        if columns == self.last_columns:
            return
        self.last_columns = columns
        for i, card in enumerate(self.cards):
            row = i // columns
            col = i % columns
            self.layout.addWidget(
                card,
                row,
                col,
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop,
            )

    def column_count(self):
        if self.width() <= 0:
            return 1
        base_width = 210
        return max(1, self.width() // base_width)

    def set_compact(self, compact):
        self.compact = compact
        self.layout.setSpacing(10 if compact else 12)
        self.relayout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.relayout()


class SwitchListRow(QtWidgets.QFrame):
    def __init__(self, switch, parent=None):
        super().__init__(parent)
        self.switch = switch
        self.setObjectName("SwitchRow")

        self.status_dot = QtWidgets.QFrame()
        self.status_dot.setObjectName("StatusDot")
        self.status_dot.setFixedSize(10, 10)

        self.name_label = QtWidgets.QLabel(switch.name)
        self.name_label.setObjectName("RowName")
        self.ip_label = QtWidgets.QLabel(switch.ip)
        self.ip_label.setObjectName("RowIp")

        identity = QtWidgets.QVBoxLayout()
        identity.setSpacing(2)
        identity.addWidget(self.name_label)
        identity.addWidget(self.ip_label)

        self.change_label = QtWidgets.QLabel("Last change --")
        self.change_label.setObjectName("RowMeta")

        self.status_pill = QtWidgets.QLabel("UNKNOWN")
        self.status_pill.setObjectName("RowStatusPill")

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(12)
        layout.addWidget(self.status_dot)
        layout.addLayout(identity, stretch=2)
        layout.addWidget(self.change_label, stretch=1)
        layout.addWidget(self.status_pill)

        self.update_status("unknown", None)

    def update_status(self, status, last_change):
        self.setProperty("status", status)
        self.status_dot.setProperty("status", status)
        self.status_pill.setProperty("status", status)
        self.status_pill.setText(status.upper())

        if last_change:
            self.change_label.setText(f"Last change {format_time(last_change)}")
        else:
            self.change_label.setText("Last change --")

        apply_status_glow(self, status, blur_radius=12, strength=90)
        for widget in (self, self.status_dot, self.status_pill):
            widget.style().unpolish(widget)
            widget.style().polish(widget)


class SwitchListView(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.layout = QtWidgets.QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(10)

    def set_rows(self, rows):
        while self.layout.count():
            item = self.layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
        self.rows = list(rows)
        for row in self.rows:
            self.layout.addWidget(row)
        self.layout.addStretch(1)


class PollWorker(QtCore.QObject):
    finished = QtCore.Signal(object)
    error = QtCore.Signal(str)

    def __init__(
        self,
        switches,
        states,
        ping_timeout,
        email_cfg,
        config_dir,
        last_status_email_at,
        status_email_interval,
        state_path,
        state_write_on_change,
        poll_interval,
    ):
        super().__init__()
        self.switches = switches
        self.states = states
        self.ping_timeout = ping_timeout
        self.email_cfg = email_cfg
        self.config_dir = config_dir
        self.last_status_email_at = last_status_email_at
        self.status_email_interval = status_email_interval
        self.state_path = state_path
        self.state_write_on_change = state_write_on_change
        self.poll_interval = poll_interval

    @QtCore.Slot()
    def run(self):
        try:
            now = datetime.now()
            results = []
            alerts = []
            state_changed = False

            for switch in self.switches:
                is_up = monitor.ping_host(switch.ip, self.ping_timeout)
                results.append(is_up)
                state = self.states.get(switch.name)
                if not state:
                    state = monitor.SwitchState()
                    self.states[switch.name] = state
                    state_changed = True

                previous = state.last_status
                state.last_status = is_up
                state.last_checked = now

                if previous is None or previous != is_up:
                    state.last_change = now
                    if not is_up:
                        state.down_since = now
                    else:
                        state.down_since = None
                    state_changed = True

                    if previous is True and not is_up and self.email_cfg.get(
                        "alerts_enabled", True
                    ):
                        alerts.append(f"{switch.name} ({switch.ip}) is DOWN")

            if self.email_cfg.get("enabled", False) and self.email_cfg.get(
                "alerts_enabled", True
            ):
                for alert in alerts:
                    subject = (
                        f"{self.email_cfg.get('subject_prefix', '[Switch Monitor]')} ALERT"
                    )
                    monitor.send_email(subject, alert, self.email_cfg, self.config_dir)

            if self.email_cfg.get("enabled", False) and self.email_cfg.get(
                "status_enabled", False
            ):
                should_send = False
                if self.last_status_email_at is None:
                    should_send = True
                elif self.status_email_interval.total_seconds() <= 0:
                    should_send = True
                elif now - self.last_status_email_at >= self.status_email_interval:
                    should_send = True

                if should_send:
                    subject = (
                        f"{self.email_cfg.get('subject_prefix', '[Switch Monitor]')} Status"
                    )
                    report = monitor.build_status_report(self.switches, self.states)
                    monitor.send_email(subject, report, self.email_cfg, self.config_dir)
                    self.last_status_email_at = now

            next_poll_at = now + timedelta(seconds=self.poll_interval)

            if self.state_path and (not self.state_write_on_change or state_changed):
                monitor.save_state(self.state_path, self.states)

            summary = monitor.summarize(results)
            status_map = {}
            for switch in self.switches:
                state = self.states.get(switch.name)
                if not state or state.last_status is None:
                    status_map[switch.name] = "unknown"
                else:
                    status_map[switch.name] = "up" if state.last_status else "down"

            payload = {
                "checked_at": now,
                "next_poll_at": next_poll_at,
                "summary": summary,
                "status_map": status_map,
                "last_status_email_at": self.last_status_email_at,
            }
            self.finished.emit(payload)
        except Exception as exc:  # pragma: no cover
            self.error.emit(str(exc))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, config_path):
        super().__init__()
        self.setWindowTitle("Switch Monitor")
        self.resize(1180, 820)

        self.config_path = config_path
        self.config, self.config_dir = monitor.load_config(config_path)
        self.switches = monitor.parse_switches(self.config, self.config_dir)
        self.states = self._load_states()

        self.poll_interval = self.config["poll_interval_seconds"]
        self.ping_timeout = self.config["ping_timeout_ms"]
        self.state_write_on_change = self.config.get("state_write_on_change", False)
        self.email_cfg = self.config.get("email", {})

        self.state_path = self._resolve_path(self.config.get("state_file", ""))
        self.last_status_email_at = None
        self.status_email_interval = timedelta(
            minutes=max(0, int(self.email_cfg.get("status_interval_minutes", 0)))
        )

        self.poll_in_progress = False
        self.state_warning_shown = False
        self.pending_reload = False

        self._build_ui()
        self._apply_styles()
        self._start_poll()

    def _resolve_path(self, path_value):
        path_value = (path_value or "").strip()
        if not path_value:
            return ""
        if not QtCore.QDir.isAbsolutePath(path_value):
            return str(QtCore.QDir(self.config_dir).filePath(path_value))
        return path_value

    def _load_states(self):
        if not self.config.get("state_file"):
            return {}
        return monitor.load_state(self._resolve_path(self.config.get("state_file")))

    def _build_ui(self):
        main = QtWidgets.QWidget()
        main.setObjectName("MainWidget")
        layout = QtWidgets.QVBoxLayout(main)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName("MainTabs")
        self.tabs.addTab(self._build_dashboard(), "Dashboard")
        self.tabs.addTab(self._build_switches(), "Switches")
        self.tabs.addTab(self._build_settings(), "Settings")

        layout.addWidget(self.tabs)
        self.setCentralWidget(main)

    def _build_dashboard(self):
        dashboard = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(dashboard)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(20)

        header = QtWidgets.QHBoxLayout()
        header.setSpacing(24)

        title_block = QtWidgets.QVBoxLayout()
        eyebrow = QtWidgets.QLabel("Network Operations")
        eyebrow.setObjectName("Eyebrow")
        title = QtWidgets.QLabel("Switch Monitor")
        title.setObjectName("Title")
        subtitle = QtWidgets.QLabel("Live ICMP status across your site switches.")
        subtitle.setObjectName("Subtitle")
        title_block.addWidget(eyebrow)
        title_block.addWidget(title)
        title_block.addWidget(subtitle)

        header.addLayout(title_block, stretch=1)

        self.last_checked_value = QtWidgets.QLabel("--")
        self.next_poll_value = QtWidgets.QLabel("--")
        self.summary_value = QtWidgets.QLabel("--")

        meta_layout = QtWidgets.QHBoxLayout()
        meta_layout.setSpacing(12)
        meta_layout.addWidget(self._meta_card("Last checked", self.last_checked_value))
        meta_layout.addWidget(self._meta_card("Next poll at", self.next_poll_value))
        meta_layout.addWidget(self._meta_card("Summary", self.summary_value))
        header.addLayout(meta_layout)

        self.compact_toggle = ToggleSwitch()
        self.compact_toggle.toggled.connect(self._set_compact_view)
        toggle_label = QtWidgets.QLabel("List view")
        toggle_label.setObjectName("ToggleLabel")
        toggle_wrap = QtWidgets.QHBoxLayout()
        toggle_wrap.setSpacing(8)
        toggle_wrap.addWidget(toggle_label)
        toggle_wrap.addWidget(self.compact_toggle)
        toggle_container = QtWidgets.QWidget()
        toggle_container.setLayout(toggle_wrap)
        header.addWidget(
            toggle_container,
            alignment=QtCore.Qt.AlignmentFlag.AlignBottom,
        )

        layout.addLayout(header)

        self.grid = SwitchGrid()
        cards = [SwitchCard(switch) for switch in self.switches]
        self.card_map = {switch.name: card for switch, card in zip(self.switches, cards)}
        self.grid.set_cards(cards)

        self.list_view = SwitchListView()
        rows = [SwitchListRow(switch) for switch in self.switches]
        self.list_row_map = {switch.name: row for switch, row in zip(self.switches, rows)}
        self.list_view.set_rows(rows)

        self.card_scroll = QtWidgets.QScrollArea()
        self.card_scroll.setObjectName("ScrollArea")
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setWidget(self.grid)

        self.list_scroll = QtWidgets.QScrollArea()
        self.list_scroll.setObjectName("ListScrollArea")
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setWidget(self.list_view)

        self.view_stack = QtWidgets.QStackedWidget()
        self.view_stack.addWidget(self.card_scroll)
        self.view_stack.addWidget(self.list_scroll)
        self._apply_view_mode(self.compact_toggle.isChecked())

        layout.addWidget(self.view_stack)
        return dashboard

    def _meta_card(self, label, value_label):
        frame = QtWidgets.QFrame()
        frame.setObjectName("MetaCard")
        frame_layout = QtWidgets.QVBoxLayout(frame)
        frame_layout.setSpacing(6)
        label_widget = QtWidgets.QLabel(label)
        label_widget.setObjectName("MetaLabel")
        value_label.setObjectName("MetaValue")
        frame_layout.addWidget(label_widget)
        frame_layout.addWidget(value_label)
        return frame

    def _build_settings(self):
        settings = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(settings)
        outer_layout.setContentsMargins(16, 16, 16, 16)
        outer_layout.setSpacing(12)

        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("SettingsScroll")
        scroll.setWidgetResizable(True)

        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(14)

        self._settings_general = self._settings_group_general()
        self._settings_logging = self._settings_group_logging()
        self._settings_output = self._settings_group_output()
        self._settings_email = self._settings_group_email()

        layout.addWidget(self._settings_general)
        layout.addWidget(self._settings_logging)
        layout.addWidget(self._settings_output)
        layout.addWidget(self._settings_email)
        layout.addStretch(1)

        scroll.setWidget(container)
        outer_layout.addWidget(scroll)

        actions = QtWidgets.QHBoxLayout()
        actions.addStretch(1)
        self.save_button = QtWidgets.QPushButton("Save settings")
        self.save_button.clicked.connect(self._save_settings)
        actions.addWidget(self.save_button)
        outer_layout.addLayout(actions)

        self._load_settings_fields()
        return settings

    def _build_switches(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QtWidgets.QLabel("Switch list")
        title.setObjectName("SectionTitle")
        layout.addWidget(title)

        self.switches_path_label = QtWidgets.QLabel("")
        self.switches_path_label.setObjectName("PathLabel")
        layout.addWidget(self.switches_path_label)

        self.switches_status_label = QtWidgets.QLabel("")
        self.switches_status_label.setObjectName("StatusLabel")
        layout.addWidget(self.switches_status_label)

        self.switches_table = QtWidgets.QTableWidget(0, 2)
        self.switches_table.setObjectName("SwitchesTable")
        self.switches_table.setHorizontalHeaderLabels(["Name", "IP Address"])
        self.switches_table.horizontalHeader().setStretchLastSection(True)
        self.switches_table.horizontalHeader().setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        self.switches_table.horizontalHeader().setSectionResizeMode(
            1, QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        self.switches_table.verticalHeader().setVisible(False)
        self.switches_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.switches_table.setAlternatingRowColors(True)
        layout.addWidget(self.switches_table, stretch=1)

        button_row = QtWidgets.QHBoxLayout()
        self.switches_add_button = QtWidgets.QPushButton("Add row")
        self.switches_remove_button = QtWidgets.QPushButton("Remove selected")
        self.switches_reload_button = QtWidgets.QPushButton("Reload")
        self.switches_save_button = QtWidgets.QPushButton("Save")

        self.switches_add_button.clicked.connect(self._add_switch_row)
        self.switches_remove_button.clicked.connect(self._remove_selected_rows)
        self.switches_reload_button.clicked.connect(self._load_switches_table)
        self.switches_save_button.clicked.connect(self._save_switches_table)

        button_row.addWidget(self.switches_add_button)
        button_row.addWidget(self.switches_remove_button)
        button_row.addStretch(1)
        button_row.addWidget(self.switches_reload_button)
        button_row.addWidget(self.switches_save_button)
        layout.addLayout(button_row)

        self._load_switches_table()
        return page

    def _settings_group_general(self):
        group = QtWidgets.QGroupBox("General")
        layout = QtWidgets.QFormLayout(group)
        layout.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        layout.setFormAlignment(QtCore.Qt.AlignmentFlag.AlignTop)

        self.switches_file_input = QtWidgets.QLineEdit()
        layout.addRow("Switches file", self._path_row(self.switches_file_input, False))

        self.poll_interval_input = QtWidgets.QSpinBox()
        self.poll_interval_input.setRange(10, 3600)
        self.poll_interval_input.setSuffix(" sec")
        layout.addRow("Poll interval", self.poll_interval_input)

        self.ping_timeout_input = QtWidgets.QSpinBox()
        self.ping_timeout_input.setRange(100, 10000)
        self.ping_timeout_input.setSingleStep(100)
        self.ping_timeout_input.setSuffix(" ms")
        layout.addRow("Ping timeout", self.ping_timeout_input)

        self.state_file_input = QtWidgets.QLineEdit()
        layout.addRow("State file", self._path_row(self.state_file_input, False))

        self.state_write_on_change_input = QtWidgets.QCheckBox("Write only on change")
        layout.addRow("", self.state_write_on_change_input)
        return group

    def _settings_group_logging(self):
        group = QtWidgets.QGroupBox("Logging")
        layout = QtWidgets.QFormLayout(group)

        self.logging_enabled_input = QtWidgets.QCheckBox("Enable log files")
        self.logging_enabled_input.toggled.connect(self._toggle_logging_fields)
        layout.addRow("", self.logging_enabled_input)

        self.logging_dir_input = QtWidgets.QLineEdit()
        layout.addRow("Log directory", self._path_row(self.logging_dir_input, True))
        return group

    def _settings_group_output(self):
        group = QtWidgets.QGroupBox("CLI Output")
        layout = QtWidgets.QFormLayout(group)

        self.output_timestamps_input = QtWidgets.QCheckBox("Show timestamps")
        self.output_headers_input = QtWidgets.QCheckBox("Show headers")
        layout.addRow("", self.output_timestamps_input)
        layout.addRow("", self.output_headers_input)
        return group

    def _settings_group_email(self):
        group = QtWidgets.QGroupBox("Email")
        layout = QtWidgets.QFormLayout(group)

        self.email_enabled_input = QtWidgets.QCheckBox("Enable email")
        self.email_alerts_input = QtWidgets.QCheckBox("Send alerts on down")
        self.email_status_input = QtWidgets.QCheckBox("Send periodic status")
        layout.addRow("", self.email_enabled_input)
        layout.addRow("", self.email_alerts_input)
        layout.addRow("", self.email_status_input)

        self.email_status_interval_input = QtWidgets.QSpinBox()
        self.email_status_interval_input.setRange(0, 1440)
        self.email_status_interval_input.setSuffix(" min")
        layout.addRow("Status interval", self.email_status_interval_input)

        self.smtp_host_input = QtWidgets.QLineEdit()
        layout.addRow("SMTP host", self.smtp_host_input)

        self.smtp_port_input = QtWidgets.QSpinBox()
        self.smtp_port_input.setRange(1, 65535)
        layout.addRow("SMTP port", self.smtp_port_input)

        self.smtp_username_input = QtWidgets.QLineEdit()
        layout.addRow("SMTP username", self.smtp_username_input)

        self.smtp_password_input = QtWidgets.QLineEdit()
        self.smtp_password_input.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        layout.addRow("SMTP password", self.smtp_password_input)

        self.smtp_password_env_input = QtWidgets.QLineEdit()
        layout.addRow("SMTP password env", self.smtp_password_env_input)

        self.smtp_tls_input = QtWidgets.QCheckBox("Use TLS (STARTTLS)")
        self.smtp_ssl_input = QtWidgets.QCheckBox("Use SSL")
        layout.addRow("", self.smtp_tls_input)
        layout.addRow("", self.smtp_ssl_input)

        self.email_from_input = QtWidgets.QLineEdit()
        layout.addRow("From address", self.email_from_input)

        self.email_to_input = QtWidgets.QPlainTextEdit()
        self.email_to_input.setFixedHeight(70)
        layout.addRow("To addresses", self.email_to_input)

        self.subject_prefix_input = QtWidgets.QLineEdit()
        layout.addRow("Subject prefix", self.subject_prefix_input)
        return group

    def _path_row(self, line_edit, is_directory):
        button = QtWidgets.QPushButton("Browse")
        button.setObjectName("BrowseButton")
        if is_directory:
            button.clicked.connect(lambda: self._browse_directory(line_edit))
        else:
            button.clicked.connect(lambda: self._browse_file(line_edit))

        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(line_edit, stretch=1)
        layout.addWidget(button)
        return row

    def _browse_file(self, line_edit):
        start_dir = self.config_dir
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select file", start_dir, "All Files (*.*)"
        )
        if path:
            line_edit.setText(self._to_config_path(path))

    def _browse_directory(self, line_edit):
        start_dir = self.config_dir
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Select folder", start_dir
        )
        if path:
            line_edit.setText(self._to_config_path(path))

    def _to_config_path(self, path):
        try:
            rel = os.path.relpath(path, self.config_dir)
        except ValueError:
            return path
        if not rel.startswith(".."):
            return rel
        return path

    def _toggle_logging_fields(self, enabled):
        self.logging_dir_input.setEnabled(enabled)

    def _load_settings_fields(self):
        output_cfg = self.config.get("output", {})
        logging_cfg = self.config.get("logging", {})
        email_cfg = self.config.get("email", {})

        self.switches_file_input.setText(self.config.get("switches_file", ""))
        self.poll_interval_input.setValue(self.config.get("poll_interval_seconds", 300))
        self.ping_timeout_input.setValue(self.config.get("ping_timeout_ms", 1000))
        self.state_file_input.setText(self.config.get("state_file", ""))
        self.state_write_on_change_input.setChecked(
            self.config.get("state_write_on_change", False)
        )

        self.logging_enabled_input.setChecked(logging_cfg.get("enabled", False))
        self.logging_dir_input.setText(logging_cfg.get("directory", ""))
        self._toggle_logging_fields(self.logging_enabled_input.isChecked())

        self.output_timestamps_input.setChecked(output_cfg.get("show_timestamps", True))
        self.output_headers_input.setChecked(output_cfg.get("show_headers", True))

        self.email_enabled_input.setChecked(email_cfg.get("enabled", False))
        self.email_alerts_input.setChecked(email_cfg.get("alerts_enabled", True))
        self.email_status_input.setChecked(email_cfg.get("status_enabled", False))
        self.email_status_interval_input.setValue(
            int(email_cfg.get("status_interval_minutes", 60))
        )
        self.smtp_host_input.setText(email_cfg.get("smtp_host", ""))
        self.smtp_port_input.setValue(int(email_cfg.get("smtp_port", 587)))
        self.smtp_username_input.setText(email_cfg.get("smtp_username", ""))
        self.smtp_password_input.setText(email_cfg.get("smtp_password", ""))
        self.smtp_password_env_input.setText(email_cfg.get("smtp_password_env", ""))
        self.smtp_tls_input.setChecked(email_cfg.get("use_tls", True))
        self.smtp_ssl_input.setChecked(email_cfg.get("use_ssl", False))
        self.email_from_input.setText(email_cfg.get("from_address", ""))
        to_list = email_cfg.get("to_addresses", [])
        self.email_to_input.setPlainText("\n".join(to_list))
        self.subject_prefix_input.setText(email_cfg.get("subject_prefix", ""))

    def _save_settings(self):
        new_config = copy.deepcopy(self.config)
        new_config["poll_interval_seconds"] = int(self.poll_interval_input.value())
        new_config["ping_timeout_ms"] = int(self.ping_timeout_input.value())
        new_config["switches_file"] = self.switches_file_input.text().strip()
        new_config["state_file"] = self.state_file_input.text().strip()
        new_config["state_write_on_change"] = self.state_write_on_change_input.isChecked()

        output_cfg = new_config.get("output", {})
        if not isinstance(output_cfg, dict):
            output_cfg = {}
        output_cfg["show_timestamps"] = self.output_timestamps_input.isChecked()
        output_cfg["show_headers"] = self.output_headers_input.isChecked()
        new_config["output"] = output_cfg

        logging_cfg = new_config.get("logging", {})
        if not isinstance(logging_cfg, dict):
            logging_cfg = {}
        logging_cfg["enabled"] = self.logging_enabled_input.isChecked()
        logging_cfg["directory"] = self.logging_dir_input.text().strip()
        new_config["logging"] = logging_cfg

        email_cfg = new_config.get("email", {})
        if not isinstance(email_cfg, dict):
            email_cfg = {}
        email_cfg["enabled"] = self.email_enabled_input.isChecked()
        email_cfg["alerts_enabled"] = self.email_alerts_input.isChecked()
        email_cfg["status_enabled"] = self.email_status_input.isChecked()
        email_cfg["status_interval_minutes"] = int(
            self.email_status_interval_input.value()
        )
        email_cfg["smtp_host"] = self.smtp_host_input.text().strip()
        email_cfg["smtp_port"] = int(self.smtp_port_input.value())
        email_cfg["smtp_username"] = self.smtp_username_input.text().strip()
        email_cfg["smtp_password"] = self.smtp_password_input.text()
        email_cfg["smtp_password_env"] = self.smtp_password_env_input.text().strip()
        email_cfg["use_tls"] = self.smtp_tls_input.isChecked()
        email_cfg["use_ssl"] = self.smtp_ssl_input.isChecked()
        email_cfg["from_address"] = self.email_from_input.text().strip()
        email_cfg["subject_prefix"] = self.subject_prefix_input.text().strip()

        raw_to = self.email_to_input.toPlainText().replace(",", "\n")
        to_addresses = [line.strip() for line in raw_to.splitlines() if line.strip()]
        email_cfg["to_addresses"] = to_addresses
        new_config["email"] = email_cfg

        try:
            monitor.validate_config(new_config)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Config error", str(exc))
            return

        try:
            if os.path.exists(self.config_path):
                shutil.copyfile(self.config_path, f"{self.config_path}.bak")
            with open(self.config_path, "w", encoding="utf-8") as handle:
                json.dump(new_config, handle, indent=2)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "Save error", str(exc))
            return

        self._request_reload()
        QtWidgets.QMessageBox.information(self, "Settings", "Settings saved.")

    def _apply_styles(self):
        font = QtGui.QFont("Segoe UI", 10)
        self.setFont(font)
        self.setStyleSheet(
            """
            QWidget#MainWidget {
              background: qradialgradient(cx:0.1, cy:0.2, radius:0.9,
                fx:0.1, fy:0.2, stop:0 #1a2630, stop:0.4 #131c22, stop:1 #0d1419);
            }
            QLabel#Eyebrow {
              text-transform: uppercase;
              letter-spacing: 3px;
              color: #708090;
              font-size: 9px;
            }
            QLabel#Title {
              font-size: 24px;
              font-weight: 600;
              color: #f1f5f9;
            }
            QLabel#Subtitle {
              color: #9aa6b2;
              font-size: 12px;
            }
            QFrame#MetaCard {
              background: rgba(24, 32, 38, 0.9);
              border-radius: 12px;
              padding: 10px 14px;
              border: 1px solid rgba(255, 255, 255, 0.06);
            }
            QLabel#MetaLabel {
              color: #7b8794;
              font-size: 9px;
              letter-spacing: 2px;
            }
            QLabel#MetaValue {
              font-size: 13px;
              font-weight: 600;
              color: #f1f5f9;
            }
            QScrollArea#ScrollArea {
              border: none;
              background: transparent;
            }
            QScrollArea#ListScrollArea {
              border: none;
              background: transparent;
            }
            QFrame#SwitchCard {
              background: #121a20;
              border-radius: 14px;
              border: 1px solid rgba(255, 255, 255, 0.06);
              padding: 10px;
            }
            QFrame#SwitchCard[status="up"] {
              border-left: 4px solid #1c9b66;
            }
            QFrame#SwitchCard[status="down"] {
              border-left: 4px solid #d04a43;
            }
            QFrame#SwitchCard[status="unknown"] {
              border-left: 4px solid #c8912b;
            }
            QLabel#CardName {
              font-size: 11px;
              font-weight: 600;
              color: #e2e8f0;
            }
            QLabel#CardIp {
              font-family: Consolas, monospace;
              color: #93a4b4;
              font-size: 9px;
            }
            QLabel#StatusPill {
              padding: 3px 8px;
              border-radius: 12px;
              font-size: 8px;
              font-weight: 700;
              letter-spacing: 2px;
              color: #6db6c8;
              background: rgba(18, 88, 104, 0.35);
            }
            QLabel#StatusPill[status="up"] {
              color: #34d399;
              background: rgba(16, 111, 79, 0.35);
            }
            QLabel#StatusPill[status="down"] {
              color: #f87171;
              background: rgba(125, 41, 38, 0.35);
            }
            QLabel#StatusPill[status="unknown"] {
              color: #f3d37a;
              background: rgba(134, 101, 33, 0.35);
            }
            QFrame#Port {
              background: rgba(255, 255, 255, 0.08);
              border-radius: 3px;
            }
            QFrame#SwitchRow {
              background: #10171d;
              border-radius: 10px;
              border: 1px solid rgba(255, 255, 255, 0.05);
            }
            QFrame#SwitchRow[status="up"] {
              border-left: 4px solid #1c9b66;
            }
            QFrame#SwitchRow[status="down"] {
              border-left: 4px solid #d04a43;
            }
            QFrame#SwitchRow[status="unknown"] {
              border-left: 4px solid #c8912b;
            }
            QFrame#StatusDot {
              border-radius: 5px;
              background: #33424e;
            }
            QFrame#StatusDot[status="up"] {
              background: #1c9b66;
            }
            QFrame#StatusDot[status="down"] {
              background: #d04a43;
            }
            QFrame#StatusDot[status="unknown"] {
              background: #c8912b;
            }
            QLabel#RowName {
              color: #e2e8f0;
              font-size: 12px;
              font-weight: 600;
            }
            QLabel#RowIp {
              color: #93a4b4;
              font-size: 11px;
              font-family: Consolas, monospace;
            }
            QLabel#RowMeta {
              color: #94a3b8;
              font-size: 11px;
            }
            QLabel#RowStatusPill {
              padding: 3px 8px;
              border-radius: 12px;
              font-size: 9px;
              letter-spacing: 2px;
              font-weight: 700;
              color: #6db6c8;
              background: rgba(18, 88, 104, 0.35);
            }
            QLabel#RowStatusPill[status="up"] {
              color: #34d399;
              background: rgba(16, 111, 79, 0.35);
            }
            QLabel#RowStatusPill[status="down"] {
              color: #f87171;
              background: rgba(125, 41, 38, 0.35);
            }
            QLabel#RowStatusPill[status="unknown"] {
              color: #f3d37a;
              background: rgba(134, 101, 33, 0.35);
            }
            QLabel#ToggleLabel {
              color: #9aa6b2;
              font-size: 11px;
            }
            QTabWidget::pane {
              border: none;
            }
            QTabBar::tab {
              background: #1b252c;
              color: #9aa6b2;
              padding: 8px 16px;
              border-top-left-radius: 8px;
              border-top-right-radius: 8px;
              margin-right: 6px;
            }
            QTabBar::tab:selected {
              background: #222f36;
              color: #f1f5f9;
            }
            QLabel#SectionTitle {
              color: #e2e8f0;
              font-size: 14px;
              font-weight: 600;
            }
            QLabel#PathLabel {
              color: #8fa1b2;
              font-size: 11px;
            }
            QLabel#StatusLabel {
              color: #c4b27d;
              font-size: 11px;
            }
            QGroupBox {
              color: #cbd5e1;
              border: 1px solid rgba(255, 255, 255, 0.06);
              border-radius: 12px;
              margin-top: 10px;
              padding: 10px;
            }
            QGroupBox::title {
              subcontrol-origin: margin;
              left: 10px;
              padding: 0 6px;
            }
            QLineEdit, QSpinBox, QPlainTextEdit {
              background: #0f161c;
              border: 1px solid rgba(255, 255, 255, 0.08);
              border-radius: 6px;
              padding: 4px 6px;
              color: #e2e8f0;
            }
            QLineEdit:disabled {
              color: #7b8794;
              background: #0c1217;
            }
            QCheckBox {
              color: #cbd5e1;
            }
            QTableWidget#SwitchesTable {
              background: #0f161c;
              border: 1px solid rgba(255, 255, 255, 0.08);
              gridline-color: rgba(255, 255, 255, 0.06);
              color: #e2e8f0;
              alternate-background-color: #111c23;
            }
            QHeaderView::section {
              background: #1b252c;
              color: #d2dae2;
              border: none;
              padding: 6px;
            }
            QPushButton#BrowseButton, QPushButton {
              background: #1f2b33;
              color: #e2e8f0;
              border: 1px solid rgba(255, 255, 255, 0.1);
              border-radius: 8px;
              padding: 6px 14px;
            }
            QPushButton#BrowseButton:hover, QPushButton:hover {
              background: #25323b;
            }
            QPushButton#BrowseButton:pressed, QPushButton:pressed {
              background: #2b3b46;
            }
            """
        )

    def _reload_config(self):
        try:
            self.config, self.config_dir = monitor.load_config(self.config_path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Config error", str(exc))
            return

        self.switches = monitor.parse_switches(self.config, self.config_dir)
        self.states = self._load_states()
        self.poll_interval = self.config["poll_interval_seconds"]
        self.ping_timeout = self.config["ping_timeout_ms"]
        self.state_write_on_change = self.config.get("state_write_on_change", False)
        self.email_cfg = self.config.get("email", {})
        self.state_path = self._resolve_path(self.config.get("state_file", ""))
        self.status_email_interval = timedelta(
            minutes=max(0, int(self.email_cfg.get("status_interval_minutes", 0)))
        )

        cards = [SwitchCard(switch) for switch in self.switches]
        self.card_map = {switch.name: card for switch, card in zip(self.switches, cards)}
        self.grid.set_cards(cards)

        rows = [SwitchListRow(switch) for switch in self.switches]
        self.list_row_map = {switch.name: row for switch, row in zip(self.switches, rows)}
        self.list_view.set_rows(rows)
        self._apply_view_mode(self.compact_toggle.isChecked())

        self._load_settings_fields()
        self._sync_cards_from_states()
        self._load_switches_table()

    def _sync_cards_from_states(self):
        up = down = unknown = 0
        last_checked = None
        for switch in self.switches:
            state = self.states.get(switch.name)
            status = "unknown"
            if state and state.last_status is not None:
                status = "up" if state.last_status else "down"
            if status == "up":
                up += 1
            elif status == "down":
                down += 1
            else:
                unknown += 1

            if state and state.last_checked:
                if last_checked is None or state.last_checked > last_checked:
                    last_checked = state.last_checked

            card = self.card_map.get(switch.name)
            if card:
                card.update_status(
                    status,
                    state.last_checked if state else None,
                    state.last_change if state else None,
                )
            row = self.list_row_map.get(switch.name)
            if row:
                row.update_status(status, state.last_change if state else None)

        parts = [f"{up} up", f"{down} down"]
        if unknown:
            parts.append(f"{unknown} unknown")
        self.summary_value.setText(" | ".join(parts))
        self.last_checked_value.setText(format_dt(last_checked))
        next_poll = datetime.now() + timedelta(seconds=self.poll_interval)
        self.next_poll_value.setText(format_time(next_poll))

    def _switches_file_path(self):
        path_value = (self.config.get("switches_file") or "").strip()
        if not path_value:
            return ""
        if not QtCore.QDir.isAbsolutePath(path_value):
            return str(QtCore.QDir(self.config_dir).filePath(path_value))
        return path_value

    def _load_switches_table(self):
        path = self._switches_file_path()
        self.switches_table.setRowCount(0)
        if not path:
            self.switches_path_label.setText("Switches file: not set")
            self.switches_status_label.setText(
                "Set a switches file path in the Settings tab."
            )
            self._set_switches_controls_enabled(False)
            return

        rel_path = self._to_config_path(path)
        self.switches_path_label.setText(f"Switches file: {rel_path}")
        self.switches_status_label.setText("")
        self._set_switches_controls_enabled(True)

        try:
            switches = monitor.read_switches_csv(path)
        except Exception as exc:
            self.switches_status_label.setText(f"Unable to read switches file: {exc}")
            return

        self.switches_table.setRowCount(len(switches))
        for row, switch in enumerate(switches):
            name_item = QtWidgets.QTableWidgetItem(switch.name)
            ip_item = QtWidgets.QTableWidgetItem(switch.ip)
            self.switches_table.setItem(row, 0, name_item)
            self.switches_table.setItem(row, 1, ip_item)

    def _set_switches_controls_enabled(self, enabled):
        self.switches_table.setEnabled(enabled)
        self.switches_add_button.setEnabled(enabled)
        self.switches_remove_button.setEnabled(enabled)
        self.switches_reload_button.setEnabled(enabled)
        self.switches_save_button.setEnabled(enabled)

    def _add_switch_row(self):
        row = self.switches_table.rowCount()
        self.switches_table.insertRow(row)
        self.switches_table.setItem(row, 0, QtWidgets.QTableWidgetItem(""))
        self.switches_table.setItem(row, 1, QtWidgets.QTableWidgetItem(""))
        self.switches_table.setCurrentCell(row, 0)

    def _remove_selected_rows(self):
        selected = self.switches_table.selectionModel().selectedRows()
        rows = sorted((index.row() for index in selected), reverse=True)
        for row in rows:
            self.switches_table.removeRow(row)

    def _save_switches_table(self):
        path = self._switches_file_path()
        if not path:
            QtWidgets.QMessageBox.warning(
                self, "Switches", "Switches file path is not set."
            )
            return

        entries = []
        for row in range(self.switches_table.rowCount()):
            name_item = self.switches_table.item(row, 0)
            ip_item = self.switches_table.item(row, 1)
            name = name_item.text().strip() if name_item else ""
            ip = ip_item.text().strip() if ip_item else ""
            if not name and not ip:
                continue
            if not name or not ip:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Switches",
                    "Each row must include both Name and IP address.",
                )
                return
            entries.append((name, ip))

        if not entries:
            QtWidgets.QMessageBox.warning(
                self, "Switches", "Add at least one switch before saving."
            )
            return

        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            if os.path.exists(path):
                shutil.copyfile(path, f"{path}.bak")
            with open(path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["name", "ip"])
                writer.writerows(entries)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "Switches", str(exc))
            return

        self.switches_status_label.setText("Switch list saved.")
        self._request_reload()

    def _request_reload(self):
        self.pending_reload = True
        if not self.poll_in_progress:
            self.pending_reload = False
            self._reload_config()

    def _start_poll(self):
        if self.poll_in_progress:
            return
        self.poll_in_progress = True

        self.thread = QtCore.QThread(self)
        self.worker = PollWorker(
            switches=self.switches,
            states=self.states,
            ping_timeout=self.ping_timeout,
            email_cfg=self.email_cfg,
            config_dir=self.config_dir,
            last_status_email_at=self.last_status_email_at,
            status_email_interval=self.status_email_interval,
            state_path=self.state_path,
            state_write_on_change=self.state_write_on_change,
            poll_interval=self.poll_interval,
        )
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._on_poll_finished)
        self.worker.error.connect(self._on_poll_error)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    def _on_poll_finished(self, payload):
        self.poll_in_progress = False
        self.last_status_email_at = payload.get("last_status_email_at")
        if self.pending_reload:
            self.pending_reload = False
            self._reload_config()
        else:
            checked_at = payload.get("checked_at")
            next_poll_at = payload.get("next_poll_at")
            self.last_checked_value.setText(format_dt(checked_at))
            self.next_poll_value.setText(format_time(next_poll_at))
            self.summary_value.setText(payload.get("summary", "--"))

            status_map = payload.get("status_map", {})
            for switch in self.switches:
                card = self.card_map.get(switch.name)
                state = self.states.get(switch.name)
                status = status_map.get(switch.name, "unknown")
                if card:
                    card.update_status(
                        status,
                        state.last_checked if state else None,
                        state.last_change if state else None,
                    )
                row = self.list_row_map.get(switch.name)
                if row:
                    row.update_status(status, state.last_change if state else None)

        QtCore.QTimer.singleShot(self.poll_interval * 1000, self._start_poll)

    def _on_poll_error(self, message):
        self.poll_in_progress = False
        QtWidgets.QMessageBox.warning(self, "Poll error", message)
        QtCore.QTimer.singleShot(self.poll_interval * 1000, self._start_poll)

    def _set_compact_view(self, enabled):
        self._apply_view_mode(enabled)

    def _apply_view_mode(self, list_mode):
        if list_mode:
            self.view_stack.setCurrentWidget(self.list_scroll)
        else:
            self.view_stack.setCurrentWidget(self.card_scroll)


def main():
    parser = argparse.ArgumentParser(description="Switch Monitor GUI (PySide6).")
    parser.add_argument(
        "-c",
        "--config",
        default="config.json",
        help="Path to config JSON file",
    )
    args = parser.parse_args()

    app = QtWidgets.QApplication(sys.argv)
    try:
        window = MainWindow(args.config)
    except Exception as exc:
        print(f"GUI startup error: {exc}", file=sys.stderr)
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
