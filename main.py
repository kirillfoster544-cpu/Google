import os
import asyncio
import tempfile
import shutil
import zipfile
from pathlib import Path
from typing import Optional

import requests
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import CommandStart
from aiogram.types import Message
from vosk import Model, KaldiRecognizer

import subprocess
import json as _json


# -----------------
# ENV
# -----------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# Vosk model (Russian small by default). You can change to EN model if needed.
VOSK_MODEL_DIR = os.getenv("VOSK_MODEL_DIR", "vosk-model")
VOSK_MODEL_URL = os.getenv(
    "VOSK_MODEL_URL",
    "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip"
)

# Audio conversion
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
TARGET_SR = int(os.getenv("TARGET_SR", "16000"))

MAX_SECONDS = int(os.getenv("MAX_SECONDS", "300"))  # limit per message (avoid huge files)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is empty. Set Railway variable BOT_TOKEN")


bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()

_model: Optional[Model] = None


# -----------------
# Model download
# -----------------
def _safe_extract_zip(zip_path: Path, dest_dir: Path):
    # basic safe unzip (avoid zip slip)
    with zipfile.ZipFile(zip_path, "r") as z:
        for member in z.infolist():
            p = Path(member.filename)
            if p.is_absolute() or ".." in p.parts:
                continue
            z.extract(member, dest_dir)


def ensure_model() -> Model:
    global _model
    if _model is not None:
        return _model

    model_dir = Path(VOSK_MODEL_DIR)
    if model_dir.exists() and any(model_dir.iterdir()):
        _model = Model(str(model_dir))
        return _model

    model_dir.mkdir(parents=True, exist_ok=True)

    # download
    print(f"[vosk] downloading model from: {VOSK_MODEL_URL}")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        zpath = td / "model.zip"
        with requests.get(VOSK_MODEL_URL, stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(zpath, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        f.write(chunk)

        # extract to temp, then move inner folder to model_dir
        _safe_extract_zip(zpath, td / "unzipped")
        # find first folder that contains "am" directory (vosk model structure)
        candidate = None
        for p in (td / "unzipped").rglob("*"):
            if p.is_dir() and (p / "am").exists():
                candidate = p
                break
        if candidate is None:
            raise RuntimeError("Could not find Vosk model folder after unzip")

        # move contents to model_dir
        # If model_dir empty, copy tree
        for item in candidate.iterdir():
            dest = model_dir / item.name
            if item.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)

    _model = Model(str(model_dir))
    print("[vosk] model ready")
    return _model


# -----------------
# Audio conversion + STT
# -----------------
def convert_to_wav_16k(src: Path, dst: Path):
    # Convert any audio/voice/video-note to mono 16k WAV
    cmd = [
        FFMPEG_PATH,
        "-y",
        "-i", str(src),
        "-ac", "1",
        "-ar", str(TARGET_SR),
        "-vn",
        str(dst),
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def transcribe_wav(wav_path: Path) -> str:
    model = ensure_model()
    rec = KaldiRecognizer(model, TARGET_SR)
    rec.SetWords(False)

    with open(wav_path, "rb") as f:
        while True:
            data = f.read(4000)
            if len(data) == 0:
                break
            rec.AcceptWaveform(data)

    result = _json.loads(rec.FinalResult())
    return (result.get("text") or "").strip()


async def download_telegram_file(file_id: str, suffix: str) -> Path:
    file = await bot.get_file(file_id)
    # file.file_path like "voice/file_123.ogg"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        await bot.download_file(file.file_path, destination=tmp.name)
        return Path(tmp.name)


def is_too_long(message: Message) -> bool:
    dur = None
    if message.voice:
        dur = message.voice.duration
    elif message.audio:
        dur = message.audio.duration
    elif message.video_note:
        dur = message.video_note.duration
    elif message.video:
        dur = message.video.duration
    if dur is None:
        return False
    return dur > MAX_SECONDS


# -----------------
# Handlers
# -----------------
@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🎙️ <b>Голос → Текст</b>\n\n"
        "Пришли мне:\n"
        "• голосовое\n"
        "• аудио файл\n"
        "• кружок (video note)\n\n"
        "Я отвечу точным текстом.\n"
        f"Лимит: до <b>{MAX_SECONDS}</b> секунд."
    )


@dp.message(F.voice | F.audio | F.video_note | F.video)
async def handle_media(message: Message):
    if is_too_long(message):
        await message.answer(f"⛔️ Слишком длинно. Лимит {MAX_SECONDS} секунд.")
        return

    await message.answer("⏳ Распознаю…")

    # pick file_id + suffix
    file_id = None
    suffix = ".bin"
    if message.voice:
        file_id = message.voice.file_id
        suffix = ".ogg"
    elif message.audio:
        file_id = message.audio.file_id
        suffix = ".mp3"
    elif message.video_note:
        file_id = message.video_note.file_id
        suffix = ".mp4"
    elif message.video:
        file_id = message.video.file_id
        suffix = ".mp4"

    if not file_id:
        await message.answer("Не вижу файл. Пришли голос/аудио/кружок.")
        return

    src = None
    wav = None
    try:
        src = await download_telegram_file(file_id, suffix=suffix)
        wav = Path(tempfile.mktemp(suffix=".wav"))
        convert_to_wav_16k(src, wav)

        text = transcribe_wav(wav)
        if not text:
            await message.answer("🤷‍♂️ Не смог распознать (слишком тихо/шум). Попробуй ещё раз.")
            return

        await message.answer(f"📝 <b>Текст:</b>\n\n{text}")

    except subprocess.CalledProcessError:
        await message.answer("Ошибка конвертации аудио (ffmpeg). Проверь, что ffmpeg установлен.")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    finally:
        for p in [src, wav]:
            try:
                if p and Path(p).exists():
                    Path(p).unlink()
            except Exception:
                pass


@dp.message()
async def fallback(message: Message):
    await message.answer("Пришли голосовое/аудио/кружок — я сделаю текст. /start")


async def main():
    # warm up model in background (optional)
    # ensure_model()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())