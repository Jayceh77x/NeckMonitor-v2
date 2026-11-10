"""Run A's unchanged FastAPI application with a private D-drive bench database."""
import os
from pathlib import Path
import sys


def main():
    workspace = Path(__file__).resolve().parents[3]
    runtime = Path('D:/Espressif/local-integration/neckmonitor')
    for name in ('data', 'logs', 'evidence', 'tmp'):
        (runtime / name).mkdir(parents=True, exist_ok=True)
    os.environ.update({
        'DATABASE_URL': 'sqlite:///' + (runtime / 'data/bench.db').as_posix(),
        'REDIS_URL': 'redis://127.0.0.1:6379/0',
        'ENV': 'bench-local',
        'CORS_ORIGINS': ','.join('http://' + host + ':' + port
                               for host in ('127.0.0.1', 'localhost')
                               for port in ('5173', '8080')),
        'TEMP': str(runtime / 'tmp'),
        'TMP': str(runtime / 'tmp'),
        'PYTHONUTF8': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
    sys.dont_write_bytecode = True
    os.chdir(runtime)
    sys.path.insert(0, str(workspace / '云端'))
    import uvicorn
    print('BENCH LOCAL: unchanged teammate backend; dedicated SQLite database on D:', flush=True)
    print('Docs: http://127.0.0.1:8080/docs', flush=True)
    print('Redis may be unavailable: offline status does not mean that ingestion failed.', flush=True)
    uvicorn.run('app.main:app', host='127.0.0.1', port=8080, log_level='info')


if __name__ == '__main__':
    main()
