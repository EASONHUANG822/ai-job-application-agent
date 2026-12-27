"""把录音变成文字，全在这台电脑上。作战室的语音输入用它，由 找岗位/hearing.py 启动，不用自己运行。

模型：Qwen3-ASR-1.7B（Apache-2.0，8 位压缩版 mlx-community/Qwen3-ASR-1.7B-8bit），用 mlx-audio（MIT）跑，都在这个文件夹里。
真人中英混说 70 段，它错 10%，Whisper large-v3-turbo 错 29%；没人说话时 Whisper 会编字。4 位压缩版更小，但长录音会一直重复，不用。

重装：cd voice && uv venv --python 3.12 env && uv pip install --compile-bytecode --python env/bin/python -r requirements.txt
      env/bin/hf download mlx-community/Qwen3-ASR-1.7B-8bit --revision a8379a2e2f9e313c9292cdf1af4055ab56d50d55 --local-dir models/Qwen3-ASR-1.7B-8bit

录音从启动它的程序那里直接传进来，只在内存里。启动时系统就禁止它联网、禁止它写硬盘（hearing.py 的 CAGE）。
一问一答：来一行 {"size": 字节数, "words": 常说的词} 再加录音本身，回一行 {"text": 文字}，出错回 {"error": 错误的类型}。
"""
import io
import json
import socket
import sys
from pathlib import Path

import av
import mlx.core as mx
import numpy as np
from mlx_audio.stt.utils import load_model

MODEL = Path(__file__).resolve().parent / "models" / "Qwen3-ASR-1.7B-8bit"
RATE = 16000


def samples(sound: bytes) -> np.ndarray:
    """网页录的 webm、mp4 都行。"""
    out, to = [], av.AudioResampler(format="s16", layout="mono", rate=RATE)
    with av.open(io.BytesIO(sound)) as c:
        for frame in c.decode(audio=0):
            out += [f.to_ndarray().ravel() for f in to.resample(frame)]
    out += [f.to_ndarray().ravel() for f in to.resample(None)]
    return np.concatenate(out).astype(np.float32) / 32768


def hear(model, sound: bytes, words: str) -> str:
    wave = samples(sound)
    # 先不说是什么语言，听几个字：没人说话的时候这样是空的；说了是中文，它就会编一句出来
    if not model.generate(wave, system_prompt=words, max_tokens=12).text.strip():
        return ""
    # 再当中文听：夹着的英文、整句的英文都还是英文；不说的话，它有时会把整句翻成英文
    return model.generate(wave, system_prompt=words, language="Chinese", max_tokens=40 + 12 * len(wave) // RATE).text.strip()


def main() -> None:
    line = socket.socket(fileno=int(sys.argv[1]))
    line.settimeout(float(sys.argv[2]))  # 这么久没人说话就退出，把内存还回去
    model = load_model(str(MODEL))
    model.generate(np.zeros(RATE, np.float32), max_tokens=2)  # 先跑一遍，第一句才不慢
    with line, line.makefile("rb") as ask:
        while True:
            try:
                head = ask.readline()
            except TimeoutError:
                return
            if not head:
                return
            want = json.loads(head)
            sound = ask.read(want["size"])
            try:
                got = {"text": hear(model, sound, want["words"])}
            except Exception as e:  # noqa: BLE001  坏录音：说一声，接着等下一段
                got = {"error": type(e).__name__}
            del sound
            mx.clear_cache()
            line.sendall(json.dumps(got).encode() + b"\n")


if __name__ == "__main__":
    main()
