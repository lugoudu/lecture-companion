#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""前台麦克风自检：在终端窗口直接打印电平结果，用于触发/验证麦克风授权。"""
import numpy as np
import sounddevice as sd

print("=" * 46)
print(" 麦克风自检开始：正在录音 5 秒，请随便说句话…")
print(" （如果弹出麦克风授权对话框，请点「允许」）")
print("=" * 46)
try:
    rec = sd.rec(int(5 * 16000), samplerate=16000, channels=1, dtype="float32")
    sd.wait()
    rms = float(np.sqrt((rec ** 2).mean()))
    peak = float(np.abs(rec).max())
    print(f" RMS={rms:.5f}  峰值={peak:.4f}")
    if rms > 0.003:
        print(" ✅ 麦克风正常，有声音进来！转写应当恢复。")
    else:
        print(" ❌ 仍是静音：已授权但没声音 → 检查系统设置-声音-输入设备与音量")
except Exception as e:
    print(" ❌ 设备打开失败:", str(e)[:120])
