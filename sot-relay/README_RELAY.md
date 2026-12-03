# Sea of Tactics — WebSocket Relay Server

Самодостаточный Python WebSocket-ретранслятор для онлайн-матчей по коду комнаты (`PIRAT-42`, `BRIGG-17`, до 4 игроков в слотах `0..3`).

## Требования

- Python 3.9+
- Библиотека `websockets` (`pip install websockets`)

## Быстрый старт (локально или на Linux VPS)

```bash
cd Server
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip websockets

python3 relay_server.py --host 0.0.0.0 --port 8765
```

На Windows (PowerShell):

```powershell
cd Server
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install websockets
python relay_server.py --host 0.0.0.0 --port 8765
```

Откройте порт в фаерволе (если используете `ufw`):

```bash
sudo ufw allow 8765/tcp
```

## Запуск как `systemd`-сервис на Linux VPS

1. Скопируйте `relay_server.py` на сервер, например в `/opt/seaoftactics-relay/relay_server.py`, и создайте там `.venv` с `websockets`.
2. Создайте юнит `/etc/systemd/system/seaoftactics-relay.service`:

```ini
[Unit]
Description=Sea of Tactics WebSocket Relay Server
After=network.target

[Service]
Type=simple
User=www-data
WorkingDirectory=/opt/seaoftactics-relay
ExecStart=/opt/seaoftactics-relay/.venv/bin/python /opt/seaoftactics-relay/relay_server.py --host 0.0.0.0 --port 8765
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

3. Включите и запустите сервис:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now seaoftactics-relay
sudo systemctl status seaoftactics-relay
```

Логи в реальном времени:

```bash
journalctl -u seaoftactics-relay -f
```

## Подключение для WebGL по HTTPS (`wss://`)

Браузеры блокируют незашифрованные `ws://` соединения со страниц, открытых по `https://` (Mixed Content). Для WebGL-хостинга по HTTPS поставьте перед ретранслятором Nginx с TLS (Let's Encrypt) и проксируйте `wss://yourdomain.example/ws` на `http://127.0.0.1:8765`:

```nginx
location /ws {
    proxy_pass http://127.0.0.1:8765;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 3600s;
}
```

После этого укажите `wss://yourdomain.example/ws` в настройках игры (**Настройки → Сервер мультиплеера**).
