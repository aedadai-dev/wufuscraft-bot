<div align="center">
  <h1>🎮 WufusCraft Telegram Bot</h1>
  <p><i>Автоматизация приёма заявок на Minecraft сервер с интеграцией Discord</i></p>
</div>

![Python](https://img.shields.io/badge/Python-3.9+-blue?style=for-the-badge&logo=python)
![python-telegram-bot](https://img.shields.io/badge/python--telegram--bot-20.x-green?style=for-the-badge&logo=telegram)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite)
![Status](https://img.shields.io/badge/Status-Active-brightgreen?style=for-the-badge)

---

## 💡 Концепция

Бот для Minecraft сервера WufusCraft, который автоматизирует процесс приёма заявок от игроков. Вместо ручной обработки заявок в чате — структурированная анкета, мгновенные уведомления администраторам и автоматическая выдача доступа.

**Ключевая задача:** сократить время обработки заявки с 10 минут до 30 секунд.

---

## ✨ Возможности

| Функция | Описание |
|---------|----------|
| 📝 Анкета из 9 вопросов | Последовательный опрос, валидация ответов |
| 👨‍💼 Админ-панель | Одобрение/отклонение через кнопки |
| 📩 Личные сообщения | Отправка уведомлений игрокам |
| 🎮 Discord интеграция | Автоматическая выдача роли на сервере |
| 🔗 Игровая группа | Автоматическая выдача ссылки при одобрении |
| 🚫 Чёрный список | Блокировка отказанных пользователей |
| 📊 Статистика | Просмотр в реальном времени |
| 🔍 Поиск | Быстрый поиск игроков по ID или username |

---

## 🏗️ Технологии

- Python 3.9+
- python-telegram-bot 20.x (Telegram Bot API)
- discord.py (Discord Bot API)
- SQLite (база данных)
- aiohttp (асинхронные HTTP запросы)
- systemd (автозапуск на сервере)

---

## 📁 Структура проекта
wufuscraft-bot/
├── bot.py # Основной скрипт Telegram бота
├── main.py # Скрипт Discord бота
├── bot.db # SQLite база данных (создаётся автоматически)
├── requirements.txt # Зависимости
└── README.md # Документация
