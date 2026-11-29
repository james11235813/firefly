"""UI interaction and redraw regressions. These checks never open audio devices."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog

from sonicfire.core.config import AppConfig
from sonicfire.core.datastore import DataStore
from sonicfire.core.schedule import ScheduleError, parse_frequencies
from sonicfire.ui import setup_panel
from sonicfire.ui.plots import LivePlots
from sonicfire.ui.widgets import DeviceCard, FieldSpec, NoWheelComboBox, edit_dataclass


_APP = None


@pytest.fixture(scope='session')
def app():
    global _APP
    _APP = QApplication.instance() or QApplication([])
    _APP.setQuitOnLastWindowClosed(False)
    return _APP


def wheel(target):
    event=QWheelEvent(QPointF(10,10),QPointF(10,10),QPoint(0,0),QPoint(0,-120),
                      Qt.NoButton,Qt.NoModifier,Qt.ScrollUpdate,False)
    QApplication.sendEvent(target,event)
    return event


def test_closed_dropdown_ignores_wheel_but_keyboard_works(app):
    box=NoWheelComboBox(); box.addItems(['A','B','C']); box.setCurrentIndex(1)
    assert not wheel(box).isAccepted()
    assert box.currentText()=='B'
    QTest.keyClick(box,Qt.Key_Down)
    assert box.currentText()=='C'
    box.setEditable(True); box.setCurrentIndex(1)
    wheel(box)
    assert box.currentIndex()==1


def test_setup_and_device_selectors_use_no_wheel_control(app,monkeypatch):
    monkeypatch.setattr(setup_panel,'output_devices',lambda: [])
    panel=setup_panel.SetupPanel(AppConfig())
    assert panel.findChildren(QComboBox)
    assert all(isinstance(w,NoWheelComboBox) for w in panel.findChildren(QComboBox))
    card=DeviceCard('Sensor','',lambda:[('A','A'),('B','B')],lambda p: None,lambda: None)
    card.refresh(); wheel(card.combo)
    assert card.combo.currentData()=='A'


def test_settings_choices_have_friendly_labels_and_stable_values(app,monkeypatch):
    obj=SimpleNamespace(profile='auto')
    def accept(dialog):
        box=dialog.findChild(NoWheelComboBox)
        assert box.itemText(0)=='Detect automatically' and box.itemData(0)=='auto'
        wheel(box)
        assert box.currentData()=='auto'
        box.setCurrentIndex(1)
        return QDialog.Accepted
    monkeypatch.setattr(QDialog,'exec',accept)
    assert edit_dataclass(None,'Settings',obj,[FieldSpec('profile','Camera type','choice',
                          [('auto','Detect automatically'),('hikmicro_mini2_v2','HIKMICRO Mini2 V2')])])
    assert obj.profile=='hikmicro_mini2_v2'


def test_unrelated_form_edits_do_not_rebuild_program(app,monkeypatch):
    monkeypatch.setattr(setup_panel,'output_devices',lambda: [])
    panel=setup_panel.SetupPanel(AppConfig())
    original=setup_panel.build_schedule
    calls=[]
    def build(*args,**kwargs):
        calls.append(args)
        return original(*args,**kwargs)
    monkeypatch.setattr(setup_panel,'build_schedule',build)
    panel.name.setText('New run name'); panel.notes.setPlainText('New note'); panel.fuel.setText('Test fuel')
    assert calls==[]
    panel.freq.setText('20-40')
    assert len(calls)==1
    panel.amp.setValue(60)
    assert len(calls)==2 and panel.schedule.peak_amplitude_pct==60


def test_preview_paint_uses_cached_vectors(app,monkeypatch):
    monkeypatch.setattr(setup_panel,'output_devices',lambda: [])
    cfg=AppConfig(); cfg.setup.freq_spec='20-5019'; cfg.setup.volume_mode='triangle_each_step'
    panel=setup_panel.SetupPanel(cfg)
    def fail(*args,**kwargs): pytest.fail('Painting must not recalculate schedule values')
    monkeypatch.setattr(panel.schedule,'frequency_at',fail)
    monkeypatch.setattr(panel.schedule,'amplitude_at',fail)
    monkeypatch.setattr(panel.schedule,'signal_at',fail)
    panel.signal_preview.grab()
    paths=panel.signal_preview._paths
    panel.signal_preview.grab()
    assert panel.signal_preview._paths is paths


def test_extreme_frequency_range_is_rejected_before_expansion():
    with pytest.raises(ScheduleError,match='5000'):
        parse_frequencies('20-24000',.00001)
    assert len(parse_frequencies('1,20-5018'))==5000


def test_plots_skip_unchanged_data_and_refresh_new_data_window_and_reset(app,monkeypatch):
    store=DataStore(); store.now=lambda: 20
    store.add('SPL',30,'dB','sound',t=19)
    plots=LivePlots(store)
    original=store.window
    reads=[]
    def read(*args):
        reads.append(args)
        return original(*args)
    monkeypatch.setattr(store,'window',read)
    plots.refresh(); plots.refresh()
    assert len(reads)==1
    store.add('SPL',100,'dB','sound',t=19.5)
    plots.refresh()
    assert len(reads)==2
    assert store.latest('SPL')[1]==100
    assert plots.curves['sound']['SPL'].opts['downsampleMethod']=='peak'
    plots.window=60; plots.refresh()
    assert len(reads)==3
    plots.reset(); plots.refresh()
    assert len(reads)==4
    plots.close()


def test_header_style_only_changes_with_state(app,monkeypatch):
    import sonicfire.ui.main_window as main
    cfg=AppConfig()
    cfg.save=lambda *args: None
    monkeypatch.setattr(main.AppConfig,'load',lambda: cfg)
    monkeypatch.setattr(main,'list_cameras',lambda: [])
    monkeypatch.setattr(setup_panel,'output_devices',lambda: [])
    window=main.MainWindow(); window.timer.stop()
    calls=[]
    original=window.badge.setStyleSheet
    def style(text): calls.append(text); original(text)
    monkeypatch.setattr(window.badge,'setStyleSheet',style)
    window._update_header(); window._update_header(); window._update_header()
    assert len(calls)==1
    window.runner.state='error'; window._update_header()
    assert len(calls)==2
    assert all(isinstance(w,NoWheelComboBox) for w in window.findChildren(QComboBox))
    window.close()


def test_duration_modes_keep_separate_values(app,monkeypatch):
    monkeypatch.setattr(setup_panel,'output_devices',lambda: [])
    cfg=AppConfig(); s=cfg.setup
    s.freq_spec='20-30'; s.step_hz=1; s.mode='stepped'; s.duration_s=22; s.per_frequency_s=3
    panel=setup_panel.SetupPanel(cfg)
    assert panel.schedule.tone_duration==22 and panel._dur_label.text()=='Sound duration'
    panel.dur_mode.setCurrentIndex(panel.dur_mode.findData('per_frequency'))
    assert panel.duration.value()==3 and panel._dur_label.text()=='Per frequency'
    assert panel.schedule.tone_duration==33 and panel.schedule.dwell==3    # 11 frequencies x 3 s
    panel.duration.setValue(5)
    assert panel.schedule.tone_duration==55 and s.duration_s==22
    panel.dur_mode.setCurrentIndex(panel.dur_mode.findData('total'))
    assert panel.duration.value()==22 and panel.schedule.tone_duration==22 and s.per_frequency_s==5
    panel.dur_mode.setCurrentIndex(panel.dur_mode.findData('per_frequency'))
    panel.mode.setCurrentIndex(panel.mode.findData('sweep_linear'))
    assert panel._dur_label.text()=='Seconds per Hz' and panel.duration.suffix()==' s/Hz'
    assert panel.schedule.tone_duration==50    # 10 Hz swept x 5 s/Hz


def test_search_test_type_and_flameout_group(app, monkeypatch):
    from sonicfire.core.flameout import FLAME
    monkeypatch.setattr(setup_panel, 'output_devices', lambda: [])
    cfg = AppConfig()
    panel = setup_panel.SetupPanel(cfg)
    panel.test_type.setCurrentIndex(panel.test_type.findData('extinguish_search'))
    assert cfg.setup.test_type == 'extinguish_search'
    assert panel.schedule is not None and panel.schedule.volume_mode == 'ramp_each_step'
    assert 'Find extinguish volume' in panel.preview.text()
    fo = panel.flameout
    fo.method.setCurrentIndex(fo.method.findData('absolute'))
    fo.threshold.setValue(123)
    assert cfg.setup.fo_method == 'absolute' and cfg.setup.fo_threshold_c == 123
    # live test with a store and no sound: flame seen, then out (beep stubbed)
    import sonicfire.ui.flameout_panel as fp
    beeps = []
    monkeypatch.setattr(fp, 'beep', lambda: beeps.append(1))
    store = DataStore(); fo.hold.setValue(0)
    fo.attach(store, lambda: False)
    store.add('T1', 400, '°C', 'temperature')
    fo.test_btn.setChecked(True)
    assert fo.detector.state == FLAME and fo.state_lbl.text() == 'FLAME'
    store.add('T1', 50, '°C', 'temperature'); fo._poll()
    assert fo.state_lbl.text() == 'OUT' and beeps == [1]
    fo.attach(store, lambda: True); fo._poll()            # a test started: live check stops itself
    assert not fo.test_btn.isChecked()


def test_search_options_round_trip_and_relight_implies_auto(app):
    from sonicfire.ui.search_options import SearchOptions
    s = AppConfig().setup
    s.search_peak_mode = 'watch'; s.search_peak_s = 4.5; s.search_confirm_s = 3.0
    s.search_spark_s = 2.5; s.search_relight_tries = 4; s.search_relight_wait_s = 5.0
    w = SearchOptions(s)
    assert w.peak_mode.currentData() == 'watch' and w.peak_s.value() == 4.5
    assert w.confirm_s.value() == 3.0 and w.spark_s.value() == 2.5
    assert w.tries.value() == 4 and w.relight_wait.value() == 5.0
    w.peak_mode.setCurrentIndex(w.peak_mode.findData('off')); w.peak_s.setValue(7)
    w.spark_s.setValue(1.5); w.tries.setValue(6); w.relight_wait.setValue(9); w.confirm_s.setValue(1.0)
    assert (s.search_peak_mode, s.search_peak_s) == ('off', 7)
    assert (s.search_spark_s, s.search_relight_tries, s.search_relight_wait_s, s.search_confirm_s) == (1.5, 6, 9, 1.0)
    assert not s.search_auto_relight and w.auto.isEnabled() and w.confirm.isEnabled()
    w.relight.setChecked(True)
    assert s.search_auto_relight and s.search_auto_confirm and s.search_auto_continue
    assert not w.auto.isEnabled() and not w.confirm.isEnabled() and w.settle.isEnabled()
    w.settle.setValue(30)
    assert s.search_settle_s == 30
    s.search_peak_mode = 'hold'; s.search_auto_relight = False
    w.reload()
    assert w.peak_mode.currentData() == 'hold' and not w.relight.isChecked() and w.auto.isEnabled()


def test_main_window_has_igniter_card(app, monkeypatch):
    import sonicfire.ui.main_window as main
    cfg = AppConfig()
    cfg.save = lambda *args: None
    monkeypatch.setattr(main.AppConfig, 'load', lambda: cfg)
    monkeypatch.setattr(main, 'list_cameras', lambda: [])
    monkeypatch.setattr(setup_panel, 'output_devices', lambda: [])
    window = main.MainWindow(); window.timer.stop()
    assert 'igniter' in window.cards and window.igniter in window.devices
    assert window.runner.igniter is window.igniter
    window.close()
