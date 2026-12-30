// ═══════════════════════════════════════════════════════════
// J.A.R.V.I.S. // STARK-TECH VOICE ASSISTANT ENGINE
// ═══════════════════════════════════════════════════════════
let jarvisVoiceEnabled = false;

function getAdaptiveJarvisGreeting() {
    const hour = new Date().getHours();
    let timeGreeting = "Good day";
    if (hour >= 5 && hour < 12) timeGreeting = "Good morning";
    else if (hour >= 12 && hour < 17) timeGreeting = "Good afternoon";
    else timeGreeting = "Good evening";

    return `${timeGreeting}, Boss. JARVIS active. All security zones verified. How may I assist you today?`;
}

const _mainNeuralPlayer = window.AegisVoice ? new window.AegisVoice.NeuralVoicePlayer() : null;
let _companionCfg = { voice_profile: "jarvis", speech_speed: 0.98, dsp_preset: "jarvis_studio" };
window._mainTtsStreaming = false;

function streamJarvisPush(delta) {
    if (!_mainNeuralPlayer || !delta) return;
    if (!window._mainTtsStreaming) {
        const label = document.getElementById("jarvisVoiceLabel");
        _mainNeuralPlayer.onStateChange = (speaking) => {
            if (!speaking) {
                setAiState("idle");
                if (label && jarvisVoiceEnabled) label.textContent = "Voice On";
                else if (label) label.textContent = "Voice";
            } else {
                setAiState("speaking");
                if (label) label.textContent = "Speaking…";
            }
        };
        window._mainTtsStreaming = _mainNeuralPlayer.startStream({
            apiBase: API_BASE,
            profile: _companionCfg.voice_profile || "jarvis",
            speed: _companionCfg.speech_speed || 0.98,
            dsp_preset: _companionCfg.dsp_preset || "jarvis_studio",
        });
    }
    if (window._mainTtsStreaming) {
        _mainNeuralPlayer.pushStreamText(delta);
    }
}

function streamJarvisEnd(fallbackText = "") {
    if (!_mainNeuralPlayer) return;
    if (window._mainTtsStreaming) {
        window._mainTtsStreaming = false;
        _mainNeuralPlayer.endStream(fallbackText);
    }
}

function speakJarvis(text) {
    if (_mainNeuralPlayer) {
        setAiState("speaking");
        const pill = document.getElementById("jarvisVoiceToggle");
        const label = document.getElementById("jarvisVoiceLabel");
        if (pill) pill.classList.add("active");
        if (label) label.textContent = "Speaking…";
        _mainNeuralPlayer.onStateChange = (speaking) => {
            if (!speaking) {
                setAiState("idle");
                if (label && jarvisVoiceEnabled) label.textContent = "Voice On";
                else if (label) label.textContent = "Voice";
            }
        };
        _mainNeuralPlayer.speak(text, {
            apiBase: API_BASE,
            profile: _companionCfg.voice_profile || "jarvis",
            speed: _companionCfg.speech_speed || 0.98,
            dsp_preset: _companionCfg.dsp_preset || "jarvis_studio",
        });
        return;
    }

    if (!('speechSynthesis' in window)) return;

    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);

    // Voice tuning for J.A.R.V.I.S. (calm, crisp, intelligent AI pitch)
    utterance.pitch = 0.92;
    utterance.rate = 1.02;
    utterance.volume = 1.0;

    const voices = window.speechSynthesis.getVoices();
    // Prefer crisp British / English male voice for authentic J.A.R.V.I.S. cadence
    const jarvisVoice = voices.find(v =>
        (v.name.includes("Google UK English Male") || v.name.includes("Daniel") || v.name.includes("Oliver") || v.name.includes("Arthur")) && v.lang.startsWith("en")
    ) || voices.find(v => v.lang.includes("en-GB")) || voices.find(v => v.lang.includes("en"));

    if (jarvisVoice) {
        utterance.voice = jarvisVoice;
    }

    utterance.onstart = () => {
        setAiState("speaking");
        const pill = document.getElementById("jarvisVoiceToggle");
        const label = document.getElementById("jarvisVoiceLabel");
        if (pill) pill.classList.add("active");
        if (label) label.textContent = "Speaking…";
    };

    utterance.onend = () => {
        setAiState("idle");
        const label = document.getElementById("jarvisVoiceLabel");
        if (label && jarvisVoiceEnabled) label.textContent = "Voice On";
        else if (label) label.textContent = "Voice";
    };

    utterance.onerror = () => {
        setAiState("idle");
    };

    window.speechSynthesis.speak(utterance);
}

function toggleJarvisVoiceMode(explicitGreeting = false) {
    jarvisVoiceEnabled = !jarvisVoiceEnabled;
    const pill = document.getElementById("jarvisVoiceToggle");
    const label = document.getElementById("jarvisVoiceLabel");

    if (jarvisVoiceEnabled || explicitGreeting) {
        jarvisVoiceEnabled = true;
        if (pill) pill.classList.add("active");
        if (label) label.textContent = "Voice On";
        showToast("🎙️ Voice Feedback Enabled", "info");
        speakJarvis(getAdaptiveJarvisGreeting());
    } else {
        if (pill) pill.classList.remove("active");
        if (label) label.textContent = "Voice";
        if (_mainNeuralPlayer) _mainNeuralPlayer.stop();
        if ('speechSynthesis' in window) window.speechSynthesis.cancel();
        showToast("Voice Feedback Off", "info");
    }
}

// ═══════════════════════════════════════════════════════════
// CONTINUOUS HANDS-FREE VOICE ASSISTANT & COMMAND ENGINE
// ═══════════════════════════════════════════════════════════
let continuousVoiceActive = false;
let continuousRecognition = null;
let speechSilenceTimer = null;

function toggleContinuousHandsFreeVoice() {
    const btn = document.getElementById("jarvisContinuousMicBtn");
    const label = document.getElementById("continuousMicLabel");
    const hudStrip = document.getElementById("jarvisVoiceHudStrip");
    const hudText = document.getElementById("hudVoiceStatusText");
    const liveText = document.getElementById("hudLiveText");

    if (!continuousVoiceActive) {
        startContinuousVoice();
    } else {
        stopContinuousVoice();
    }
}

function startContinuousVoice() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
        showToast("Web Speech API not supported in this browser. Please use Chrome/Edge.", "error");
        return;
    }

    if (!jarvisVoiceEnabled) {
        toggleJarvisVoiceMode(true);
    }

    continuousRecognition = new SpeechRecognition();
    continuousRecognition.continuous = true;
    continuousRecognition.interimResults = true;
    continuousRecognition.lang = "en-US";

    const btn = document.getElementById("jarvisContinuousMicBtn");
    const label = document.getElementById("continuousMicLabel");
    const hudStrip = document.getElementById("jarvisVoiceHudStrip");
    const hudText = document.getElementById("hudVoiceStatusText");

    continuousRecognition.onstart = () => {
        continuousVoiceActive = true;
        if (btn) btn.classList.add("recording");
        if (label) label.textContent = "LISTENING (HANDS-FREE)";
        if (hudStrip) hudStrip.classList.add("listening");
        if (hudText) hudText.textContent = "J.A.R.V.I.S. VOICE: LISTENING…";
        setAiState("listening");
    };

    continuousRecognition.onresult = (event) => {
        let finalTranscript = "";
        let interimTranscript = "";

        for (let i = event.resultIndex; i < event.results.length; i++) {
            const transcript = event.results[i][0].transcript;
            if (event.results[i].isFinal) {
                finalTranscript += transcript;
            } else {
                interimTranscript += transcript;
            }
        }

        const currentSpeech = (finalTranscript || interimTranscript).trim();
        const liveEl = document.getElementById("hudLiveText");
        if (liveEl && currentSpeech) {
            liveEl.textContent = `"${currentSpeech}"`;
        }

        const inputEl = document.getElementById("chatInput");
        if (inputEl && currentSpeech) {
            inputEl.value = currentSpeech;
        }

        // Voice Command Interception for Approval/Rejection
        const lowerSpeech = currentSpeech.toLowerCase();
        if (lowerSpeech.includes("execute") || lowerSpeech.includes("approve") || lowerSpeech.includes("confirm") || lowerSpeech.includes("run plan")) {
            const approveBtn = document.querySelector(".btn-approve-plan");
            if (approveBtn) {
                speakJarvis("Executing plan now, Boss.");
                approveBtn.click();
                if (inputEl) inputEl.value = "";
                return;
            }
        }
        if (lowerSpeech.includes("cancel") || lowerSpeech.includes("reject") || lowerSpeech.includes("abort")) {
            const rejectBtn = document.querySelector(".btn-reject-plan");
            if (rejectBtn) {
                speakJarvis("Plan aborted, Boss.");
                rejectBtn.click();
                if (inputEl) inputEl.value = "";
                return;
            }
        }

        // Auto-send directive after brief silence (1.4 seconds)
        if (finalTranscript.trim().length > 3) {
            clearTimeout(speechSilenceTimer);
            speechSilenceTimer = setTimeout(() => {
                const form = document.getElementById("chatForm");
                if (form) {
                    form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
                }
            }, 1400);
        }
    };

    continuousRecognition.onerror = (e) => {
        console.warn("Speech error:", e.error);
    };

    continuousRecognition.onend = () => {
        if (continuousVoiceActive) {
            // Automatically restart to keep voice listening hands-free
            setTimeout(() => {
                if (continuousVoiceActive && continuousRecognition) {
                    try { continuousRecognition.start(); } catch (err) {}
                }
            }, 400);
        }
    };

    try {
        continuousRecognition.start();
    } catch (e) {
        console.error("Failed to start speech recognition:", e);
    }
}

function stopContinuousVoice() {
    continuousVoiceActive = false;
    if (continuousRecognition) {
        continuousRecognition.stop();
        continuousRecognition = null;
    }
    clearTimeout(speechSilenceTimer);

    const btn = document.getElementById("jarvisContinuousMicBtn");
    const label = document.getElementById("continuousMicLabel");
    const hudStrip = document.getElementById("jarvisVoiceHudStrip");
    const hudText = document.getElementById("hudVoiceStatusText");
    const liveText = document.getElementById("hudLiveText");

    if (btn) btn.classList.remove("recording");
    if (label) label.textContent = "START HANDS-FREE VOICE MODE";
    if (hudStrip) hudStrip.classList.remove("listening");
    if (hudText) hudText.textContent = "J.A.R.V.I.S. VOICE ASSISTANT: READY";
    if (liveText) liveText.textContent = '"Awaiting your voice command..."';
    setAiState("idle");
    showToast("Hands-free voice mode paused", "info");
}

// ═══════════════════════════════════════════════════════════
// COMPANION VOICE STUDIO & CUSTOM WAKE-WORD ENROLLMENT
// ═══════════════════════════════════════════════════════════
const _wakeRecordedSamples = [null, null, null, null];
let _wakeNoiseBlob = null;
let _neuralPollTimer = null;

async function loadCompanionVoiceSettings() {
    try {
        const res = await fetch(`${API_BASE}/api/voice/companion/status`);
        if (!res.ok) {
            const badge = document.getElementById("neuralPackBadge");
            if (badge) badge.textContent = res.status === 401 ? "Auth Required (401)" : `Unavailable (${res.status})`;
            return;
        }
        const data = await res.json();
        const cfg = data.config || {};
        _companionCfg = { ..._companionCfg, ...cfg };

        const profEl = document.getElementById("cmpVoiceProfile");
        const actEl = document.getElementById("cmpActivationMode");
        const whisperEl = document.getElementById("cmpWhisperModel");
        const dspEl = document.getElementById("cmpDspPreset");
        const spdEl = document.getElementById("cmpSpeechSpeed");
        const spdVal = document.getElementById("cmpSpeedVal");
        if (profEl && cfg.voice_profile) profEl.value = cfg.voice_profile;
        if (actEl && cfg.activation_mode) actEl.value = cfg.activation_mode;
        if (whisperEl && cfg.whisper_model) whisperEl.value = cfg.whisper_model;
        if (dspEl && cfg.dsp_preset) dspEl.value = cfg.dsp_preset;
        if (spdEl && cfg.speech_speed) {
            spdEl.value = cfg.speech_speed;
            if (spdVal) spdVal.textContent = Number(cfg.speech_speed).toFixed(2);
        }

        _renderNeuralStatus(data.neural_tts || {});
        _renderWakeWordStatus(data.wake_word || {});
    } catch {}
}

function _renderNeuralStatus(ntts) {
    const badge = document.getElementById("neuralPackBadge");
    const statusTxt = document.getElementById("neuralPackStatusText");
    const dlBtn = document.getElementById("downloadNeuralPackBtn");
    if (!badge || !statusTxt) return;

    const dl = ntts.download || {};
    if (ntts.neural_pack_installed) {
        badge.textContent = "Kokoro-82M Neural Active";
        badge.style.color = "#6ee7b7";
        statusTxt.textContent = "✅ Specialized neural voice engine ready (local offline ONNX).";
        if (dlBtn) dlBtn.style.display = "none";
        if (_neuralPollTimer) { clearInterval(_neuralPollTimer); _neuralPollTimer = null; }
    } else if (dl.status === "downloading") {
        badge.textContent = `Downloading ${dl.progress_pct || 0}%`;
        statusTxt.textContent = `Downloading ${dl.current_file || "neural model"} (${dl.progress_pct || 0}%)…`;
        if (dlBtn) dlBtn.disabled = true;
    } else if (dl.status === "error") {
        badge.textContent = "Download Error";
        statusTxt.textContent = `❌ Neural pack download failed: ${dl.error}`;
        if (dlBtn) dlBtn.disabled = false;
        if (_neuralPollTimer) { clearInterval(_neuralPollTimer); _neuralPollTimer = null; }
    } else {
        badge.textContent = "Fallback Voice Active";
        badge.style.color = "#fcd34d";
        statusTxt.textContent = "Download the Kokoro-82M Neural Voice Pack (~120 MB) for authentic JARVIS-grade human voice.";
        if (dlBtn) { dlBtn.style.display = ""; dlBtn.disabled = false; }
    }
}

function _renderWakeWordStatus(ww) {
    const el = document.getElementById("wwStatusText");
    const phraseEl = document.getElementById("wwPhraseInput");
    const sensEl = document.getElementById("wwSensitivity");
    if (!el) return;
    if (ww.enrolled && ww.profile) {
        if (phraseEl) phraseEl.value = ww.profile.phrase || "hey aegis";
        if (sensEl && ww.profile.sensitivity) sensEl.value = ww.profile.sensitivity;
        const aliases = (ww.profile.aliases || []).join(", ");
        const cons = Math.round((ww.profile.consistency || 0) * 100);
        el.textContent = `✅ Enrolled "${ww.profile.phrase}" (${ww.template_count} samples, ${cons}% consistency). Aliases: ${aliases}`;
    } else {
        el.textContent = "Not enrolled yet. Record 4 samples of your wake word above and click Enroll.";
    }
}

async function recordWakeSample(idx) {
    if (!window.AegisVoice?.recordWavSample) return;
    const btn = document.getElementById(`wwRecBtn${idx}`);
    const meter = document.getElementById("wwMeterFill");
    if (btn) { btn.disabled = true; btn.textContent = "🔴 Speaking…"; }
    try {
        const blob = await window.AegisVoice.recordWavSample(1800, (lvl) => {
            if (meter) meter.style.width = `${Math.round(lvl * 100)}%`;
        });
        _wakeRecordedSamples[idx] = blob;
        if (btn) btn.textContent = `✅ Sample ${idx + 1}`;
        showToast(`Recorded wake sample ${idx + 1}`, "success");
    } catch (err) {
        if (btn) btn.textContent = `🎙 Sample ${idx + 1}`;
        showToast(`Mic error: ${err.message}`, "error");
    } finally {
        if (btn) btn.disabled = false;
        if (meter) meter.style.width = "0%";
    }
}

async function recordWakeNoise() {
    if (!window.AegisVoice?.recordWavSample) return;
    const btn = document.getElementById("wwNoiseBtn");
    const meter = document.getElementById("wwMeterFill");
    if (btn) { btn.disabled = true; btn.textContent = "🔴 Stay quiet…"; }
    try {
        _wakeNoiseBlob = await window.AegisVoice.recordWavSample(1800, (lvl) => {
            if (meter) meter.style.width = `${Math.round(lvl * 100)}%`;
        });
        if (btn) btn.textContent = "✅ Noise Calibrated";
        showToast("Room ambient noise calibrated", "success");
    } catch (err) {
        if (btn) btn.textContent = "🔇 Room Noise";
        showToast(`Mic error: ${err.message}`, "error");
    } finally {
        if (btn) btn.disabled = false;
        if (meter) meter.style.width = "0%";
    }
}

// Wire Voice Feedback Toggle & Companion Studio
document.addEventListener("DOMContentLoaded", () => {
    const hudStatus = document.querySelector("#jarvisVoiceHudStrip .hud-voice-status");
    if (hudStatus && !hudStatus.querySelector(".voice-waveform")) {
        const wf = document.createElement("span");
        wf.className = "voice-waveform";
        wf.setAttribute("aria-hidden", "true");
        for (let i = 0; i < 5; i++) {
            const bar = document.createElement("span");
            bar.className = "wave-bar";
            wf.appendChild(bar);
        }
        const orb = document.getElementById("hudVoiceOrb");
        if (orb && orb.nextSibling) {
            hudStatus.insertBefore(wf, orb.nextSibling);
        } else {
            hudStatus.appendChild(wf);
        }
    }

    const toggleBtn = document.getElementById("jarvisVoiceToggle");
    const contBtn = document.getElementById("jarvisContinuousMicBtn");
    const cmpBtn = document.getElementById("companionModeBtn");

    if (toggleBtn) toggleBtn.addEventListener("click", () => toggleJarvisVoiceMode());
    if (contBtn) contBtn.addEventListener("click", () => toggleContinuousHandsFreeVoice());
    if (cmpBtn) {
        cmpBtn.addEventListener("click", () => {
            if (window.aegisDesktop?.enterCompanion) {
                window.aegisDesktop.enterCompanion();
            } else {
                window.open("/companion.html", "aegis_companion", "width=392,height=500");
            }
        });
    }

    const spdEl = document.getElementById("cmpSpeechSpeed");
    const spdVal = document.getElementById("cmpSpeedVal");
    if (spdEl && spdVal) {
        spdEl.addEventListener("input", () => { spdVal.textContent = Number(spdEl.value).toFixed(2); });
    }

    const saveCmpBtn = document.getElementById("saveCompanionVoiceBtn");
    if (saveCmpBtn) {
        saveCmpBtn.addEventListener("click", async () => {
            const payload = {
                voice_profile: document.getElementById("cmpVoiceProfile")?.value || "jarvis",
                activation_mode: document.getElementById("cmpActivationMode")?.value || "wake_word",
                whisper_model: document.getElementById("cmpWhisperModel")?.value || "small",
                dsp_preset: document.getElementById("cmpDspPreset")?.value || "jarvis_studio",
                speech_speed: parseFloat(document.getElementById("cmpSpeechSpeed")?.value || "0.98"),
            };
            const res = await fetch(`${API_BASE}/api/voice/companion/config`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            if (res.ok) {
                _companionCfg = await res.json();
                showToast("Companion voice settings saved", "success");
            } else {
                showToast("Failed to save companion settings", "error");
            }
        });
    }

    const audBtn = document.getElementById("auditionVoiceBtn");
    if (audBtn) {
        audBtn.addEventListener("click", () => {
            _companionCfg.voice_profile = document.getElementById("cmpVoiceProfile")?.value || "jarvis";
            _companionCfg.dsp_preset = document.getElementById("cmpDspPreset")?.value || "jarvis_studio";
            _companionCfg.speech_speed = parseFloat(document.getElementById("cmpSpeechSpeed")?.value || "0.98");
            speakJarvis("All systems nominal, Boss. NetRunner neural voice and companion mode are standing by.");
        });
    }

    const dlBtn = document.getElementById("downloadNeuralPackBtn");
    if (dlBtn) {
        dlBtn.addEventListener("click", async () => {
            const res = await fetch(`${API_BASE}/api/voice/neural/download`, { method: "POST" });
            if (res.ok) {
                _renderNeuralStatus(await res.json());
                if (!_neuralPollTimer) {
                    _neuralPollTimer = setInterval(async () => {
                        const st = await fetch(`${API_BASE}/api/voice/neural/status`);
                        if (st.ok) _renderNeuralStatus(await st.json());
                    }, 1000);
                }
            }
        });
    }

    const enrollBtn = document.getElementById("enrollWakeWordBtn");
    if (enrollBtn) {
        enrollBtn.addEventListener("click", async () => {
            const blobs = _wakeRecordedSamples.filter(Boolean);
            if (blobs.length < 2) {
                showToast("Please record at least 2 voice samples (4 recommended).", "error");
                return;
            }
            const phrase = (document.getElementById("wwPhraseInput")?.value || "hey aegis").trim();
            const sensitivity = document.getElementById("wwSensitivity")?.value || "balanced";
            const fd = new FormData();
            blobs.forEach((b, i) => fd.append("samples", b, `sample_${i}.wav`));
            if (_wakeNoiseBlob) fd.append("noise_sample", _wakeNoiseBlob, "noise.wav");

            enrollBtn.disabled = true;
            enrollBtn.textContent = "Enrolling…";
            try {
                const url = `${API_BASE}/api/voice/wake-word/enroll?phrase=${encodeURIComponent(phrase)}&sensitivity=${encodeURIComponent(sensitivity)}`;
                const res = await fetch(url, { method: "POST", body: fd });
                const data = await res.json();
                if (!res.ok) {
                    showToast(data.detail || "Wake-word enrollment failed", "error");
                } else {
                    _renderWakeWordStatus(data);
                    showToast(`Wake word "${phrase}" enrolled!`, "success");
                }
            } finally {
                enrollBtn.disabled = false;
                enrollBtn.textContent = "Enroll & Save Wake Word";
            }
        });
    }

    const testWwBtn = document.getElementById("testWakeWordBtn");
    if (testWwBtn) {
        testWwBtn.addEventListener("click", async () => {
            if (!window.AegisVoice?.recordWavSample) return;
            const statusEl = document.getElementById("wwStatusText");
            const meter = document.getElementById("wwMeterFill");
            testWwBtn.disabled = true;
            testWwBtn.textContent = "🔴 Say wake word…";
            try {
                const blob = await window.AegisVoice.recordWavSample(2200, (lvl) => {
                    if (meter) meter.style.width = `${Math.round(lvl * 100)}%`;
                });
                const fd = new FormData();
                fd.append("sample", blob, "test.wav");
                const res = await fetch(`${API_BASE}/api/voice/wake-word/test`, { method: "POST", body: fd });
                const d = await res.json();
                const aPct = Math.round((d.acoustic_score || 0) * 100);
                const pPct = Math.round((d.phonetic_score || 0) * 100);
                if (statusEl) {
                    statusEl.textContent = d.detected
                        ? `✅ MATCHED "${d.phrase}"! Acoustic: ${aPct}%, Phonetic: ${pPct}% (heard: "${d.transcript || ""}")`
                        : `❌ Not matched. Acoustic: ${aPct}%, Phonetic: ${pPct}% (heard: "${d.transcript || ""}")`;
                }
            } finally {
                testWwBtn.disabled = false;
                testWwBtn.textContent = "🎧 Test Wake Word";
                if (meter) meter.style.width = "0%";
            }
        });
    }

    const clearWwBtn = document.getElementById("clearWakeWordBtn");
    if (clearWwBtn) {
        clearWwBtn.addEventListener("click", async () => {
            const res = await fetch(`${API_BASE}/api/voice/wake-word`, { method: "DELETE" });
            if (res.ok) {
                _renderWakeWordStatus(await res.json());
                for (let i = 0; i < 4; i++) {
                    _wakeRecordedSamples[i] = null;
                    const b = document.getElementById(`wwRecBtn${i}`);
                    if (b) b.textContent = `🎙 Sample ${i + 1}`;
                }
                showToast("Wake word profile cleared", "info");
            }
        });
    }

    if ('speechSynthesis' in window) {
        window.speechSynthesis.onvoiceschanged = () => {
            window.speechSynthesis.getVoices();
        };
    }
});
