from app.__main__ import _runtime_snapshot


def test_runtime_snapshot_reports_live_linux_resources():
    result = _runtime_snapshot()
    assert result['ok'] is True
    assert result['state'] == 'RUNNING'
    assert result['os_name']
    assert result['architecture']
    assert result['cpu_count'] >= 1
    assert 0 <= float(result['ram_percent']) <= 100
    assert 0 <= float(result['disk_percent']) <= 100
    assert result['ram_total_bytes'] > 0
    assert result['disk_total_bytes'] > 0
