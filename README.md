# Edem TV для Media Station X

Меню каналов Edem для Media Station X на телевизоре Samsung: группы с логотипами,
избранное, программа передач, архив и выбор формата изображения.

Каждые 6 часов GitHub Actions скачивает свежий плейлист (секрет `EDEM_PLAYLIST_URL`)
и программу передач, собирает сайт (`build.py`) и выкладывает его на Cloudflare
(секрет `CLOUDFLARE_API_TOKEN`).

Секреты репозитория: `EDEM_PLAYLIST_URL`, `CLOUDFLARE_API_TOKEN`, `WORKER_NAME`
(имя Worker; стартовый параметр MSX: `<WORKER_NAME>.barcadi24.workers.dev`).

- `build.py` — сборка сайта в `site/`
- `static/app.html` — меню, избранное, страница канала, настройки (interaction plugin)
- `static/player.html` — плеер hls.js с форматами изображения
- `logos.json` — логотипы каналов (по названию, из базы iptv-org)

Обновить вручную: вкладка Actions → Build and deploy → Run workflow.
