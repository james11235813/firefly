"""Frequency/volume schedule and offline audio regression tests; no speakers used."""
import json
import time
import wave
from dataclasses import asdict

import numpy as np
import pytest

from sonicfire.core.config import AppConfig
from sonicfire.core.datastore import DataStore
from sonicfire.core.runner import TestRunner as Runner
from sonicfire.core.schedule import Schedule, ScheduleError, build_schedule
from sonicfire.core.session import load_session, save_session
from sonicfire.devices.tone import SAMPLE_RATE, ToneGenerator, render_program
from sonicfire.reports.video_report import _tone_wav


def test_requested_frequency_and_volume_example():
    s = build_schedule('20-30', 1, 20, 'sweep_linear', 3, 2, 'triangle', 100)
    times = np.array([2,3,8,13,18,23,24])
    f, gain = s.signal_at(times)
    assert f == pytest.approx([0,20,22.5,25,27.5,0,0])
    assert gain == pytest.approx([0,0,.5,1,.5,0,0])
    assert s.frequency_at(np.nextafter(23., 3.)) == pytest.approx(30)
    assert s.amplitude_at(np.nextafter(23., 3.)) == pytest.approx(0, abs=1e-12)
    for t, a in zip(times, gain):
        assert s.amplitude_at(t) == pytest.approx(a)


@pytest.mark.parametrize('mode', ['stepped','sweep_linear','sweep_log'])
@pytest.mark.parametrize('volume', ['constant','triangle'])
def test_scalar_and_vector_timelines_agree(mode, volume):
    s = build_schedule('20-80,40', 10, 3, mode, 1, 1, volume, 65)
    times = np.linspace(0,5,2001)
    freq, gain = s.signal_at(times)
    assert freq == pytest.approx([s.frequency_at(t) for t in times])
    assert gain == pytest.approx([s.amplitude_at(t) for t in times])
    assert gain.min() == 0 and gain.max() <= .65000001


def test_repeated_volume_ramps_at_each_frequency():
    s = build_schedule('20-22',1,6,'stepped', volume_mode='triangle_each_step', amplitude_pct=100)
    f, gain = s.signal_at(np.array([0,1,2,3,4,5,6.]))
    assert f == pytest.approx([20,20,21,21,22,22,0])
    assert gain == pytest.approx([0,1,0,1,0,1,0])
    assert 'each frequency' in s.volume_summary()


def test_ramp_then_cut_at_each_frequency():
    s = build_schedule('20-22',1,6,'stepped', volume_mode='ramp_each_step', amplitude_pct=80)
    t = np.array([0, .5, 1, 1.5, 1.989, 2, 2.5, 3.989, 4, 5.989, 6.])
    f, gain = s.signal_at(t)
    assert f == pytest.approx([20,20,20,20,20,21,21,21,22,22,0])
    assert gain == pytest.approx([0,.2,.4,.6,.7956,0,.2,.7956,0,.7956,0], abs=1e-3)
    assert [s.amplitude_at(x) for x in t] == pytest.approx(gain, abs=1e-9)
    # the cut: from ~peak to zero within the last 10 ms, never a step up
    edge = np.linspace(1.98, 2.0, 201, endpoint=False)
    _, g = s.signal_at(edge)
    assert g[edge < 1.99].min() > .79 and g[-1] < .01
    assert np.all(np.diff(g[edge >= 1.99]) <= 0)
    assert 'then cut' in s.volume_summary()
    with pytest.raises(ScheduleError, match='Stepped'):
        build_schedule('20-30',1,20,'sweep_linear',volume_mode='ramp_each_step')


def test_log_sweep_volume_midpoint_and_descending_sweep():
    s = build_schedule('20-80',1,20,'sweep_log',volume_mode='triangle',amplitude_pct=100)
    assert s.frequency_at(10) == 40 and s.amplitude_at(10) == 1
    down = build_schedule('80-20',1,20,'sweep_linear',volume_mode='triangle',amplitude_pct=40)
    assert down.frequency_at(10) == 50 and down.amplitude_at(10) == .4


@pytest.mark.parametrize('level', [0,25,100])
def test_constant_volume_preserved(level):
    s = build_schedule('20-30',1,20,'sweep_linear',volume_mode='constant',amplitude_pct=level)
    assert s.amplitude_at(5) == level/100
    assert s.amplitude_at(15) == level/100


def test_invalid_patterns_and_levels():
    with pytest.raises(ScheduleError, match='Stepped'):
        build_schedule('20-30',1,20,'sweep_linear',volume_mode='triangle_each_step')
    for level in (-1,101,float('nan')):
        with pytest.raises(ScheduleError):
            build_schedule('20',1,20,amplitude_pct=level)
    with pytest.raises(ScheduleError):
        build_schedule('20',1,20,volume_mode='unknown')


def test_program_roundtrip_and_old_session_volume(tmp_path):
    s = build_schedule('20-30',1,20,'sweep_linear',volume_mode='triangle',amplitude_pct=100)
    loaded = Schedule.from_dict(s.to_dict())
    assert loaded.amplitude_at(10) == 1 and loaded.volume_mode == 'triangle'
    old = s.to_dict(); old.pop('volume_mode'); old.pop('peak_amplitude_pct')
    data = dict(schedule=old,setup={'amplitude_pct':25},channels={},events=[],duration=20)
    (tmp_path/'session.json').write_text(json.dumps(data))
    old_session = load_session(tmp_path)
    assert old_session.schedule.amplitude_at(10) == .25
    assert old_session.schedule.volume_mode == 'constant'


@pytest.mark.parametrize('waveform', ['sine','square','triangle'])
@pytest.mark.parametrize('volume', ['constant','triangle','triangle_each_step','ramp_each_step'])
def test_live_callback_matches_offline_program(monkeypatch, waveform, volume):
    mode = 'stepped' if volume.endswith('_each_step') else 'sweep_linear'
    s = build_schedule('200,400,800',1,1,mode,volume_mode=volume,amplitude_pct=100)
    tone = ToneGenerator(); tone.waveform = waveform
    tone.set_program(s, 0)
    count, size = 8, 512
    blocks=[]
    for i in range(count):
        monkeypatch.setattr('sonicfire.devices.tone.time.perf_counter',lambda i=i: i*size/SAMPLE_RATE)
        output=np.empty((size,2),np.float32)
        tone._callback(output,size,None,None)
        assert np.array_equal(output[:,0],output[:,1])
        blocks.append(output[:,0])
    expected, _, _ = render_program(s,np.arange(count*size)/SAMPLE_RATE,waveform=waveform)
    assert np.concatenate(blocks) == pytest.approx(expected,abs=2e-7)
    assert blocks[0][0] == 0


def test_program_properties_and_stop(monkeypatch):
    now=[10.]
    monkeypatch.setattr('sonicfire.devices.tone.time.perf_counter',lambda: now[0])
    tone=ToneGenerator()
    s=build_schedule('20-30',1,20,'sweep_linear',2,2,'triangle',100)
    tone.set_program(s,10)
    assert not tone.playing and tone.amplitude == 0
    now[0]=12
    assert tone.playing and tone.frequency == 20 and tone.amplitude == 0
    now[0]=22
    assert tone.frequency == 25 and tone.amplitude == 1
    output=np.empty((512,2),np.float32)
    tone._callback(output,512,None,None)
    tone.silence()
    assert not tone.playing and tone.frequency == 0
    for i in range(4):
        tone._callback(output,512,None,None)
    assert not np.any(output)


def test_report_wav_uses_envelope_and_waveform(tmp_path):
    cfg=AppConfig(); cfg.setup.waveform='triangle'; cfg.setup.amplitude_pct=75; cfg.setup.volume_mode='triangle'
    s=build_schedule('200-400',1,1,'sweep_linear',volume_mode='triangle',amplitude_pct=75)
    save_session(tmp_path,{},asdict(cfg.setup),s,DataStore().export(),{},1)
    session=load_session(tmp_path)
    _tone_wav(session,tmp_path/'tone.wav')
    with wave.open(str(tmp_path/'tone.wav')) as f:
        samples=np.frombuffer(f.readframes(f.getnframes()),'<i2')
    sig,_,_=render_program(s,np.arange(SAMPLE_RATE)/SAMPLE_RATE,waveform='triangle')
    assert samples == pytest.approx((sig*32767).astype(np.int16),abs=1)
    assert samples[0] == 0 and abs(samples[-1]) < 5


def test_runner_logs_volume_and_saves_pattern_without_audio(tmp_path,monkeypatch):
    class SilentTone(ToneGenerator):
        def start(self,device=''): return True
    monkeypatch.setattr('sonicfire.core.runner.generate_reports',lambda *args: [])
    cfg=AppConfig(); cfg.setup.output_dir=str(tmp_path)
    cfg.setup.freq_spec='200-400'; cfg.setup.mode='sweep_linear'; cfg.setup.duration_s=.6
    cfg.setup.pre_roll_s=.1; cfg.setup.post_roll_s=.05
    cfg.setup.volume_mode='triangle'; cfg.setup.amplitude_pct=60
    store=DataStore(); tone=SilentTone(); runner=Runner(store,tone,None,[],[])
    runner.start(cfg)
    runner._thread.join(timeout=5)
    assert runner.state=='done',runner.error
    saved=load_session(runner.run_dir)
    assert saved.schedule.volume_mode=='triangle'
    assert saved.channels['Volume'].unit=='%'
    assert saved.channels['Volume'].v.max()>45
    assert saved.channels['Volume'].v[-1]==0
    assert not tone.playing


def test_program_duration_modes():
    from sonicfire.core.schedule import program_duration
    assert program_duration('20-30',1,'stepped','total',22,2) == 22
    assert program_duration('20-30',1,'stepped','per_frequency',22,2) == 22      # 11 freqs x 2 s
    assert program_duration('40, 60, 120',1,'stepped','per_frequency',0,1.5) == 4.5
    assert program_duration('20-30',1,'sweep_linear','per_frequency',0,2) == 20  # 10 Hz x 2 s/Hz
    assert program_duration('20-30, 50',1,'sweep_log','per_frequency',0,.5) == 15
    s = build_schedule('20-30',1,program_duration('20-30',1,'stepped','per_frequency',0,3),'stepped')
    assert s.dwell == 3 and len(s.steps) == 11
    for bad in (0, -1, float('nan')):
        with pytest.raises(ScheduleError):
            program_duration('20-30',1,'stepped','per_frequency',20,bad)
    with pytest.raises(ScheduleError):
        program_duration('20-30',1,'stepped','weird',20,2)
