# Ролик о боте

`mk-family-bot.mp4`: 45 секунд, 1920 × 1080, 30 кадров, без звука. Сделан по скиллу `launch-video` из
[motion-graphics-skills](https://github.com/charlie947/motion-graphics-skills): все экраны в нём настоящие,
цвета взяты из веб-чата, число позиций меню из `data/menu.json`.

`index.html` рисует любой кадр по `window.seek(секунды)`. Нужны Node 22+ и установленный Chrome, пакеты не нужны.
Если Chrome стоит в другом месте, задайте путь в переменной `CHROME`.

`shots.js` в git не лежит: это снимки экранов в base64, их делает `shoot.mjs`. Без него `index.html` пустой.

Переснять экраны (бот должен работать на `127.0.0.1:8765`) и заново записать ролик:

```bash
LLM_PROVIDER=none python -m uvicorn app.main:app --port 8765
node docs/video/shoot.mjs
node docs/video/record.mjs
```
