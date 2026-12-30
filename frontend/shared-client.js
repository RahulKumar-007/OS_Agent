/**
 * Shared AEGIS Auth, Audio Capture (16kHz PCM/WAV), Neural TTS Playback,
 * and Micro-Chime Engine reused by both Main Workspace and Companion Window.
 */
(function initAegisShared(global) {
  if (!global.__aegisAuthReady) {
    let token = "";
    let tokenPromptShown = false;

    try {
      const hashMatch = window.location.hash.match(/token=([^&]+)/);
      const urlParams = new URLSearchParams(window.location.search);
      const urlToken = hashMatch ? decodeURIComponent(hashMatch[1]) : (urlParams.get("token") || "");
      if (urlToken) {
        token = urlToken.trim();
        sessionStorage.setItem("aegis_token", token);
        urlParams.delete("token");
        const cleanSearch = urlParams.toString();
        const cleanUrl = window.location.pathname + (cleanSearch ? `?${cleanSearch}` : "");
        window.history.replaceState(null, "", cleanUrl);
      } else {
        token = sessionStorage.getItem("aegis_token") || "";
      }
    } catch {}

    global.__aegisToken = token;
    global.__aegisAuthReady = (async () => {
      if (!global.__aegisToken && global.aegisDesktop?.getAuthToken) {
        try {
          const ipcTok = await global.aegisDesktop.getAuthToken();
          if (ipcTok) {
            global.__aegisToken = String(ipcTok).trim();
            sessionStorage.setItem("aegis_token", global.__aegisToken);
          }
        } catch {}
      }
      return global.__aegisToken;
    })();

    global.aegisWsUrl = async function (path) {
      await global.__aegisAuthReady;
      const baseUrl = typeof API_BASE !== "undefined" ? API_BASE : window.location.origin;
      const base = new URL(baseUrl);
      const wsProto = base.protocol === "https:" ? "wss:" : "ws:";
      if (!global.__aegisToken) return `${wsProto}//${base.host}${path}`;
      const sep = path.includes("?") ? "&" : "?";
      return `${wsProto}//${base.host}${path}${sep}token=${encodeURIComponent(global.__aegisToken)}`;
    };

    global.aegisAuthUrl = function (url) {
      if (!global.__aegisToken) return url;
      const sep = url.includes("?") ? "&" : "?";
      return `${url}${sep}token=${encodeURIComponent(global.__aegisToken)}`;
    };

    const origFetch = window.fetch.bind(window);
    window.fetch = async function (input, init = {}) {
      const urlStr = typeof input === "string" ? input : (input?.url || "");
      const isApiCall = urlStr.includes("/api/");
      if (isApiCall) {
        await global.__aegisAuthReady;
        if (global.__aegisToken) {
          const headers = new Headers(init.headers || (typeof input !== "string" && input?.headers) || {});
          if (!headers.has("Authorization")) {
            headers.set("Authorization", `Bearer ${global.__aegisToken}`);
          }
          init = { ...init, headers };
        }
      }
      const res = await origFetch(input, init);
      if (isApiCall && res.status === 401 && !tokenPromptShown && !global.aegisDesktop?.isNative) {
        tokenPromptShown = true;
        const entered = window.prompt("AEGIS API authentication is enabled. Paste the session token:");
        if (entered && entered.trim()) {
          global.__aegisToken = entered.trim();
          sessionStorage.setItem("aegis_token", global.__aegisToken);
          tokenPromptShown = false;
          const headers = new Headers(init.headers || {});
          headers.set("Authorization", `Bearer ${global.__aegisToken}`);
          return origFetch(input, { ...init, headers });
        }
      }
      return res;
    };
  }

  // ─── Anti-Aliased Downsampler & WAV Encoder (16kHz mono PCM16) ─
  function downsampleFloat32(float32, inputRate, targetRate = 16000) {
    if (!float32 || !float32.length) return new Float32Array(0);
    if (inputRate === targetRate) return float32;
    const ratio = inputRate / targetRate;
    const newLen = Math.max(1, Math.round(float32.length / ratio));
    const out = new Float32Array(newLen);
    if (ratio > 1) {
      // Box-average (low-pass) filter prevents aliasing when downsampling 48kHz/44.1kHz -> 16kHz
      let offsetBuffer = 0;
      for (let i = 0; i < newLen; i++) {
        const nextOffset = Math.min(float32.length, Math.round((i + 1) * ratio));
        let accum = 0;
        let count = 0;
        for (let j = offsetBuffer; j < nextOffset; j++) {
          accum += float32[j];
          count++;
        }
        out[i] = count > 0 ? accum / count : float32[Math.min(offsetBuffer, float32.length - 1)];
        offsetBuffer = nextOffset;
      }
      return out;
    }
    for (let i = 0; i < newLen; i++) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const a = float32[Math.min(idx, float32.length - 1)];
      const b = float32[Math.min(idx + 1, float32.length - 1)];
      out[i] = a + (b - a) * frac;
    }
    return out;
  }

  function float32ToInt16(float32) {
    const int16 = new Int16Array(float32.length);
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return int16;
  }

  function encodeWav16k(float32Samples) {
    const pcm16 = float32ToInt16(float32Samples);
    const buffer = new ArrayBuffer(44 + pcm16.byteLength);
    const view = new DataView(buffer);
    const writeStr = (off, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + pcm16.byteLength, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, 16000, true);
    view.setUint32(28, 32000, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, pcm16.byteLength, true);
    new Int16Array(buffer, 44).set(pcm16);
    return new Blob([buffer], { type: "audio/wav" });
  }

  async function recordWavSample(durationMs = 2200, onLevel = null) {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(2048, 1, 1);
    const chunks = [];

    proc.onaudioprocess = (ev) => {
      const data = ev.inputBuffer.getChannelData(0);
      chunks.push(new Float32Array(data));
      if (onLevel) {
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i] * data[i];
        onLevel(Math.min(1, Math.sqrt(sum / data.length) * 6));
      }
    };

    src.connect(proc);
    proc.connect(ctx.destination);

    await new Promise((r) => setTimeout(r, durationMs));

    proc.disconnect();
    src.disconnect();
    stream.getTracks().forEach((t) => t.stop());
    const sr = ctx.sampleRate;
    await ctx.close();

    const totalLen = chunks.reduce((acc, c) => acc + c.length, 0);
    const merged = new Float32Array(totalLen);
    let off = 0;
    for (const c of chunks) {
      merged.set(c, off);
      off += c.length;
    }
    const resampled = downsampleFloat32(merged, sr, 16000);
    return encodeWav16k(resampled);
  }

  // ─── Neural Voice Playback + Studio Micro-Chimes ────────────────
  class NeuralVoicePlayer {
    constructor() {
      this._ctx = null;
      this._currentSource = null;
      this._abortCtrl = null;
      this._queueId = 0;
      this._streamActive = false;
      this._streamQueueId = 0;
      this._streamOpts = null;
      this._streamBuf = "";
      this._streamItems = [];
      this._streamEnded = false;
      this._streamWake = null;
      this.isSpeaking = false;
      this.muted = false;
      this.chimesEnabled = true;
      this.onStateChange = null;
    }

    _ensureCtx() {
      if (!this._ctx || this._ctx.state === "closed") {
        this._ctx = new (window.AudioContext || window.webkitAudioContext)();
      }
      if (this._ctx.state === "suspended") {
        this._ctx.resume().catch(() => {});
      }
      return this._ctx;
    }

    playChime(kind = "wake") {
      if (this.muted || !this.chimesEnabled) return;
      try {
        const ctx = this._ensureCtx();
        const now = ctx.currentTime;
        const notes =
          kind === "wake" ? [587.33, 880.0] :
          kind === "alert" ? [659.25, 523.25, 783.99] :
          kind === "done" ? [523.25, 659.25, 1046.5] :
          kind === "cancel" ? [392.0, 293.66] :
          [660.0];

        notes.forEach((freq, idx) => {
          const osc = ctx.createOscillator();
          const gain = ctx.createGain();
          osc.type = "sine";
          osc.frequency.setValueAtTime(freq, now + idx * 0.065);
          gain.gain.setValueAtTime(0.0001, now + idx * 0.065);
          gain.gain.exponentialRampToValueAtTime(0.055, now + idx * 0.065 + 0.02);
          gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.065 + 0.17);
          osc.connect(gain);
          gain.connect(ctx.destination);
          osc.start(now + idx * 0.065);
          osc.stop(now + idx * 0.065 + 0.19);
        });
      } catch {}
    }

    stop() {
      this._queueId += 1;
      this._streamActive = false;
      this._streamEnded = true;
      this._streamBuf = "";
      this._streamItems = [];
      if (this._streamWake) {
        const w = this._streamWake;
        this._streamWake = null;
        w();
      }
      if (this._abortCtrl) {
        try { this._abortCtrl.abort(); } catch {}
        this._abortCtrl = null;
      }
      if (this._currentSource) {
        try { this._currentSource.stop(); } catch {}
        this._currentSource = null;
      }
      if (this.isSpeaking) {
        this.isSpeaking = false;
        if (this.onStateChange) this.onStateChange(false);
      }
    }

    _notifyStreamLoop() {
      if (this._streamWake) {
        const w = this._streamWake;
        this._streamWake = null;
        w();
      }
    }

    _cleanStreamChunk(text) {
      return String(text || "")
        .replace(/```[\s\S]*?```/g, " ")
        .replace(/[`*_#>|]+/g, " ")
        .replace(/\s+/g, " ")
        .trim();
    }

    _enqueueStreamChunk(rawText) {
      const clean = this._cleanStreamChunk(rawText);
      if (!clean || !this._streamActive || !this._abortCtrl) return;
      const opts = this._streamOpts || {};
      const promise = this._fetchWav(
        opts.apiBase || (typeof API_BASE !== "undefined" ? API_BASE : ""),
        clean,
        opts.profile || "jarvis",
        opts.speed ?? null,
        opts.dsp_preset || null,
        this._abortCtrl.signal,
      );
      this._streamItems.push(promise);
      this._notifyStreamLoop();
    }

    startStream(opts = {}) {
      if (this.muted) return false;
      this.stop();
      this._streamActive = true;
      this._streamEnded = false;
      this._streamBuf = "";
      this._streamItems = [];
      this._streamQueueId = this._queueId;
      this._streamOpts = opts;
      this._abortCtrl = new AbortController();
      this._ensureCtx();
      this._runStreamLoop(this._streamQueueId, opts.onComplete || null);
      return true;
    }

    pushStreamText(delta) {
      if (!this._streamActive || this.muted || !delta) return;
      this._streamBuf += String(delta);

      // Flush complete sentences immediately so TTS overlaps LLM token generation,
      // while skipping common abbreviations ("e.g.", "Dr.", "vs.") and numbered list prefixes ("1.").
      const abbrevRe = /(?:\b(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|etc|e\.g|i\.e|fig|no|approx|est|vol|dept|inc|ltd|co)|\b[a-z]|\b\d+)\.$/i;
      while (true) {
        let searchFrom = 0;
        let flushed = false;
        while (searchFrom < this._streamBuf.length) {
          const slice = this._streamBuf.slice(searchFrom);
          const m = slice.match(/[.!?](?:\s+|$)/);
          if (!m) break;
          const endIdx = searchFrom + m.index + 1;
          const consumedEnd = searchFrom + m.index + m[0].length;
          const candidate = this._streamBuf.slice(0, endIdx).trim();
          const hasFollowingSpace = /\s+$/.test(m[0]);
          if (candidate.length >= 8 && !(hasFollowingSpace && abbrevRe.test(candidate))) {
            this._streamBuf = this._streamBuf.slice(consumedEnd);
            this._enqueueStreamChunk(candidate);
            flushed = true;
            break;
          }
          searchFrom = consumedEnd;
        }
        if (flushed) continue;

        // For the very first chunk, also flush on an early clause boundary for low TTFA.
        if (this._streamItems.length === 0 && !this.isSpeaking) {
          const clauseMatch = this._streamBuf.match(/^([\s\S]{28,120}?[,;:])\s+/);
          if (clauseMatch) {
            const chunk = clauseMatch[1].trim();
            this._streamBuf = this._streamBuf.slice(clauseMatch[0].length);
            this._enqueueStreamChunk(chunk);
            continue;
          }
        }
        break;
      }
    }

    endStream(fallbackText = "") {
      if (!this._streamActive) {
        if (fallbackText && !this.muted) {
          this.speak(fallbackText, this._streamOpts || {});
        }
        return;
      }
      const tail = this._streamBuf.trim();
      this._streamBuf = "";
      if (tail) {
        this._enqueueStreamChunk(tail);
      } else if (this._streamItems.length === 0 && fallbackText) {
        this._enqueueStreamChunk(fallbackText);
      }
      this._streamEnded = true;
      this._notifyStreamLoop();
    }

    async _runStreamLoop(myQueueId, onComplete) {
      try {
        const ctx = this._ensureCtx();
        while (myQueueId === this._queueId) {
          if (this._streamItems.length === 0) {
            if (this._streamEnded) break;
            await new Promise((resolve) => {
              this._streamWake = resolve;
            });
            continue;
          }
          const nextFetch = this._streamItems.shift();
          let wavBuf = null;
          try {
            wavBuf = await nextFetch;
          } catch (fetchErr) {
            if (myQueueId !== this._queueId) break;
            if (fetchErr?.name !== "AbortError") {
              console.warn("Streaming Neural TTS fetch error:", fetchErr);
            }
            continue;
          }
          if (myQueueId !== this._queueId) break;
          if (!wavBuf || wavBuf.byteLength <= 44) continue;

          let audioBuf = null;
          try {
            audioBuf = await ctx.decodeAudioData(wavBuf.slice(0));
          } catch (decodeErr) {
            console.warn("Streaming Neural TTS decode error:", decodeErr);
            continue;
          }
          if (myQueueId !== this._queueId) break;

          if (!this.isSpeaking) {
            this.isSpeaking = true;
            if (this.onStateChange) this.onStateChange(true);
          }

          await new Promise((resolve) => {
            const src = ctx.createBufferSource();
            src.buffer = audioBuf;
            src.connect(ctx.destination);
            this._currentSource = src;
            src.onended = () => {
              if (this._currentSource === src) this._currentSource = null;
              resolve();
            };
            src.start(0);
          });
        }
      } catch (err) {
        if (err?.name !== "AbortError") {
          console.warn("Streaming Neural TTS error:", err);
        }
      } finally {
        if (myQueueId === this._queueId) {
          this._streamActive = false;
          this.isSpeaking = false;
          if (this.onStateChange) this.onStateChange(false);
          if (typeof onComplete === "function") onComplete();
        }
      }
    }

    _splitSentencesClient(text) {
      const clean = String(text || "").replace(/\s+/g, " ").trim();
      if (!clean) return [];
      const raw = clean.split(/(?<=[.!?])\s+/);
      const chunks = [];
      for (const p of raw) {
        if (!p.trim()) continue;
        if (chunks.length && chunks[chunks.length - 1].length < 40 && chunks[chunks.length - 1].length + p.length < 150) {
          chunks[chunks.length - 1] += " " + p;
        } else {
          chunks.push(p.trim());
        }
      }
      return chunks.slice(0, 5);
    }

    async speak(text, opts = {}) {
      if (this.muted || !text || !text.trim()) return;
      this.stop();
      const myQueueId = this._queueId;
      const apiBase = opts.apiBase || (typeof API_BASE !== "undefined" ? API_BASE : "");
      const profile = opts.profile || "jarvis";
      const speed = opts.speed ?? null;
      const dsp_preset = opts.dsp_preset || null;

      const chunks = this._splitSentencesClient(text);
      if (!chunks.length) return;

      this.isSpeaking = true;
      if (this.onStateChange) this.onStateChange(true);

      const ctrl = new AbortController();
      this._abortCtrl = ctrl;

      try {
        const ctx = this._ensureCtx();
        // Prefetch first chunk immediately, pipeline next chunks concurrently
        let nextFetch = this._fetchWav(apiBase, chunks[0], profile, speed, dsp_preset, ctrl.signal);

        for (let i = 0; i < chunks.length; i++) {
          if (myQueueId !== this._queueId) break;
          const wavBuf = await nextFetch;
          if (myQueueId !== this._queueId) break;

          if (i + 1 < chunks.length) {
            nextFetch = this._fetchWav(apiBase, chunks[i + 1], profile, speed, dsp_preset, ctrl.signal);
          }

          if (!wavBuf || wavBuf.byteLength <= 44) continue;
          const audioBuf = await ctx.decodeAudioData(wavBuf.slice(0));
          if (myQueueId !== this._queueId) break;

          await new Promise((resolve) => {
            const src = ctx.createBufferSource();
            src.buffer = audioBuf;
            src.connect(ctx.destination);
            this._currentSource = src;
            src.onended = () => {
              if (this._currentSource === src) this._currentSource = null;
              resolve();
            };
            src.start(0);
          });
        }
      } catch (err) {
        if (err?.name !== "AbortError") {
          console.warn("Neural TTS playback fallback error:", err);
        }
      } finally {
        if (myQueueId === this._queueId) {
          this.isSpeaking = false;
          if (this.onStateChange) this.onStateChange(false);
        }
      }
    }

    async _fetchWav(apiBase, text, profile, speed, dsp_preset, signal) {
      const res = await fetch(`${apiBase}/api/voice/tts-wav`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, profile, speed, dsp_preset }),
        signal,
      });
      if (!res.ok) return null;
      return await res.arrayBuffer();
    }
  }

  // ─── Live Streaming Audio Client (/ws/companion-audio) ──────────
  class CompanionAudioStreamer {
    constructor() {
      this.ws = null;
      this.stream = null;
      this.ctx = null;
      this.proc = null;
      this.mode = "idle"; // idle | wake_armed | listening_command
      this.whisperModel = "small";
      this.onMessage = null;
      this.onLevel = null;
      this.onConnectionChange = null;
    }

    async start() {
      if (this.stream) return;
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      const src = this.ctx.createMediaStreamSource(this.stream);
      this.proc = this.ctx.createScriptProcessor(2048, 1, 1);

      this.proc.onaudioprocess = (ev) => {
        const raw = ev.inputBuffer.getChannelData(0);
        if (this.onLevel) {
          let sum = 0;
          for (let i = 0; i < raw.length; i++) sum += raw[i] * raw[i];
          this.onLevel(Math.min(1, Math.sqrt(sum / raw.length) * 6));
        }
        if (this.mode === "idle" || !this.ws || this.ws.readyState !== WebSocket.OPEN) return;
        const down = downsampleFloat32(raw, this.ctx.sampleRate, 16000);
        const pcm16 = float32ToInt16(down);
        this.ws.send(pcm16.buffer);
      };

      src.connect(this.proc);
      this.proc.connect(this.ctx.destination);
      await this._connectWs();
    }

    async _connectWs() {
      if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
        return;
      }
      const wsUrl = await global.aegisWsUrl("/ws/companion-audio");
      const sock = new WebSocket(wsUrl);
      sock.binaryType = "arraybuffer";
      this.ws = sock;

      sock.onopen = () => {
        if (this.onConnectionChange) this.onConnectionChange(true);
        this._sendMode();
      };
      sock.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "wake_detected") {
            this.mode = "listening_command";
          }
          if (this.onMessage) this.onMessage(msg);
        } catch {}
      };
      sock.onclose = () => {
        if (this.onConnectionChange) this.onConnectionChange(false);
        this.ws = null;
      };
    }

    _sendMode(opts = null) {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        const payload = {
          type: "mode",
          mode: this.mode,
          whisper_model: this.whisperModel,
        };
        if (opts && typeof opts.flush === "boolean") {
          payload.flush = opts.flush;
        }
        this.ws.send(JSON.stringify(payload));
      }
    }

    setMode(nextMode, whisperModel = null, opts = null) {
      this.mode = nextMode;
      if (whisperModel) this.whisperModel = whisperModel;
      this._sendMode(opts);
    }

    stop() {
      this.mode = "idle";
      if (this.proc) {
        try { this.proc.disconnect(); } catch {}
        this.proc = null;
      }
      if (this.ctx) {
        try { this.ctx.close(); } catch {}
        this.ctx = null;
      }
      if (this.stream) {
        this.stream.getTracks().forEach((t) => t.stop());
        this.stream = null;
      }
      if (this.ws) {
        try { this.ws.close(); } catch {}
        this.ws = null;
      }
    }
  }

  global.AegisVoice = {
    recordWavSample,
    encodeWav16k,
    NeuralVoicePlayer,
    CompanionAudioStreamer,
  };
})(window);
