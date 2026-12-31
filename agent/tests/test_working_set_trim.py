from unittest.mock import Mock, patch
import os
import pytest

from flux_worker import WorkingSetTrim


def test_ownership():
    own = Mock(pid=os.getpid()); own.is_running.return_value=True
    child = Mock(pid=os.getpid()+10); child.is_running.return_value=True; child.ppid.return_value=os.getpid()
    outsider = Mock(pid=os.getpid()+11); outsider.is_running.return_value=True; outsider.ppid.return_value=os.getpid()+5
    assert WorkingSetTrim._owned(own)
    assert WorkingSetTrim._owned(child)
    assert not WorkingSetTrim._owned(outsider)
    child.is_running.return_value=False
    assert not WorkingSetTrim._owned(child)


def test_threshold_rate_and_failure():
    trim=WorkingSetTrim()
    proc=Mock(pid=os.getpid()); proc.is_running.return_value=True
    with patch('flux_worker.os.name','nt'), patch('flux_worker.time.monotonic',side_effect=[2,2.4,3.1]), patch.object(trim,'_trim',side_effect=[True,OSError('denied')]) as call:
        trim.maybe(proc,1950)
        trim.maybe(proc,1949)
        trim.maybe(proc,1200)
        trim.maybe(proc,1200)
        assert call.call_count==2
        assert (trim.attempts,trim.succeeded)==(2,1)


def test_no_unowned_windows_handle():
    outsider=Mock(pid=os.getpid()+1); outsider.is_running.return_value=True; outsider.ppid.return_value=os.getpid()+2
    trim=WorkingSetTrim()
    with patch('flux_worker.os.name','nt'),patch.object(trim,'_trim') as call:
        trim.maybe(outsider,1000)
        call.assert_not_called()
        assert trim.attempts==0


def test_adaptive_stage_profile():
    from local_assets import stage_profile,stage_floor
    assert stage_profile("flux_worker.py","--mesh","sg",6676)=="eco"
    assert stage_floor("flux_worker.py","--mesh","eco")==6400
    assert stage_profile("v3_geometry.py","root","sg",6676)=="eco"
    assert stage_floor("v3_geometry.py","root","eco")==6300
    assert stage_profile("v3_geometry.py","root","sg",9000)=="sg"
    assert stage_profile("v3_geometry.py","root","sg",9000,1)=="eco"
    assert stage_profile("v3_albedo.py","root","sg",6676)=="sg"
    assert stage_profile("flux_worker.py","--surface","sg",4850)=="sg"
