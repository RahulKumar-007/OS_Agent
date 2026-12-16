// ═════════════════════════════════════════════════════════════════════════════
// Voice & Audio Intelligence (Phase 3)
// ═════════════════════════════════════════════════════════════════════════════

async function voiceLoadStatus() {
    const r = await apiFetch('/api/voice/status');
    if (!r.ok) return;
    const stt = r.data.stt;
    const tts = r.data.tts;

    let html = '';
    if (stt.available) {
        const eng = stt.faster_whisper ? 'faster-whisper' : 'openai-whisper';
        html += `<span class="job-badge enabled">STT: ${eng} ✓</span>`;
    } else {
        html += `<span class="job-badge disabled">STT: Not installed</span>`;
    }

    if (tts.available) {
        let engs = [];
        if (tts.pyttsx3) engs.push('pyttsx3');
        if (tts.espeak) engs.push('espeak');
        if (tts.festival) engs.push('festival');
        html += `<span class="job-badge enabled">TTS: ${engs.join(', ')} ✓</span>`;
    } else {
        html += `<span class="job-badge disabled">TTS: Not installed</span>`;
    }

    const badges = document.getElementById('voiceStatusBadges');
    if (badges) badges.innerHTML = html;
}

// Check status on load if page exists
if (document.getElementById('page-voice')) {
    setTimeout(voiceLoadStatus, 1500);
}

function voiceSwitchTab(tabId, btn) {
    document.querySelectorAll('.phase2-tab-panel[id^="voice-"]').forEach(el => el.style.display = 'none');
    document.getElementById('voice-' + tabId).style.display = 'block';

    const btns = document.getElementById('voiceTabs').querySelectorAll('.phase2-tab');
    btns.forEach(b => b.classList.remove('active'));
    btn.classList.add('active');

    if (tabId === 'library' && document.getElementById('audioLibList').innerHTML === '—') {
        audioLibBrowse();
    }
}

// ── Transcribe (Single File) ──
function voiceHandleFileSelect(input) {
    if (input.files && input.files[0]) {
        document.getElementById('voiceFilePath').value = '';
        const name = input.files[0].name;
        document.querySelector('.voice-drop-text').textContent = `Selected: ${name}`;
    }
}

async function voiceTranscribeFile() {
    const fileInput = document.getElementById('voiceFileUpload');
    const pathInput = document.getElementById('voiceFilePath').value.trim();
    const model = document.getElementById('voiceModel').value;
    const lang = document.getElementById('voiceLang').value.trim() || null;
    const saveTo = document.getElementById('voiceSaveTo').value.trim() || null;

    const btn = document.getElementById('voiceTranscribeBtn');
    btn.disabled = true;
    btn.innerHTML = '<span class="typing-indicator"><span></span><span></span><span></span></span> Transcribing...';

    document.getElementById('voiceTranscriptWrap').style.display = 'none';

    try {
        let r;
        if (pathInput) {
            // Local file path
            r = await apiFetch('/api/voice/transcribe', {
                method: 'POST',
                body: JSON.stringify({ path: pathInput, model, language: lang, save_to: saveTo })
            });
        } else if (fileInput.files && fileInput.files[0]) {
            // File upload
            const fd = new FormData();
            fd.append('file', fileInput.files[0]);
            fd.append('model', model);
            if (lang) fd.append('language', lang);

            const req = await fetch('/api/voice/transcribe-upload', {
                method: 'POST',
                body: fd
            });
            const data = await req.json();
            r = { ok: req.ok, data };
        } else {
            showToast('Please provide a file or path', 'error');
            return;
        }

        if (r.ok) {
            const d = r.data;
            document.getElementById('voiceTranscriptMeta').innerHTML = `
                <span>${escapeHtml(String(d.duration_s ?? ''))}s • ${escapeHtml(d.language)} • ${escapeHtml(d.model)}</span>
                <span>${escapeHtml(String(d.segments ?? ''))} segments</span>
            `;
            document.getElementById('voiceTranscript').textContent = d.transcript;
            document.getElementById('voiceTranscriptWrap').style.display = 'block';
            if (d.saved_to) showToast(`Saved to ${d.saved_to}`, 'success');
        } else {
            showToast('Transcription failed: ' + (r.data.detail || 'Error'), 'error');
        }
    } finally {
        btn.disabled = false;
        btn.innerHTML = '🎧 Transcribe';
    }
}

function voiceCopyTranscript() {
    const txt = document.getElementById('voiceTranscript').textContent;
    if (txt) {
        navigator.clipboard.writeText(txt);
        showToast('Transcript copied to clipboard');
    }
}

function voiceSpeakTranscript() {
    const txt = document.getElementById('voiceTranscript').textContent;
    if (txt) {
        document.getElementById('ttsSpeakText').value = txt;
        document.getElementById('voiceTabs').querySelectorAll('.phase2-tab')[2].click();
        ttsSpeak();
    }
}

// ── Batch Transcribe ──
async function voiceBatchTranscribe() {
    const path = document.getElementById('voiceBatchPath').value.trim();
    if (!path) { showToast('Directory path required', 'error'); return; }

    const output_dir = document.getElementById('voiceBatchOutputDir').value.trim() || null;
    const model = document.getElementById('voiceBatchModel').value;
    const language = document.getElementById('voiceBatchLang').value.trim() || null;
    const recursive = document.getElementById('voiceBatchRecursive').checked;

    const out = document.getElementById('voiceBatchOutput');
    out.textContent = 'Starting batch transcription...\nDepending on file count and length, this may take a while.\n';

    const r = await apiFetch('/api/voice/batch-transcribe', {
        method: 'POST',
        body: JSON.stringify({ path, model, language, recursive, output_dir })
    });

    if (r.ok) {
        const d = r.data;
        let text = `✅ Transcribed ${d.transcribed}/${d.total} files.\n\n`;
        (d.files || []).forEach(f => {
            if (f.transcript) {
                text += `✓ ${f.file.split('/').pop()} -> ${f.transcript.split('/').pop()} (${f.duration_s}s)\n`;
            } else {
                text += `❌ ${f.file.split('/').pop()} -> Error: ${f.error}\n`;
            }
        });
        out.textContent = text;
    } else {
        out.textContent = '❌ ' + (r.data.detail || 'Failed');
    }
}

// ── Text to Speech ──
async function ttsSpeak() {
    const text = document.getElementById('ttsSpeakText').value.trim();
    if (!text) { showToast('Text is required', 'error'); return; }

    const rate = parseInt(document.getElementById('ttsSpeakRate').value) || 175;
    const volume = parseFloat(document.getElementById('ttsSpeakVolume').value) || 1.0;
    const voice = document.getElementById('ttsSpeakVoice').value.trim();

    phase2Output('ttsSpeakResult', 'Speaking...');
    const r = await apiFetch('/api/voice/speak', {
        method: 'POST',
        body: JSON.stringify({ text, rate, volume, voice })
    });

    if (r.ok) {
        phase2Output('ttsSpeakResult', `✅ Finished speaking via ${r.data.engine}.`);
    } else {
        phase2Output('ttsSpeakResult', '❌ ' + (r.data.detail || 'Error'));
    }
}

async function ttsSaveFile() {
    const text = document.getElementById('ttsSaveText').value.trim();
    if (!text) { showToast('Text is required', 'error'); return; }

    const output = document.getElementById('ttsSaveOutput').value.trim() || null;
    const rate = parseInt(document.getElementById('ttsSaveRate').value) || 175;
    const voice = document.getElementById('ttsSaveVoice').value.trim();

    phase2Output('ttsSaveResult', 'Rendering audio...');
    const r = await apiFetch('/api/voice/save-speech', {
        method: 'POST',
        body: JSON.stringify({ text, output, rate, voice })
    });

    if (r.ok) {
        phase2Output('ttsSaveResult', `✅ Saved to ${r.data.path} (${r.data.size} bytes) via ${r.data.engine}.`);
    } else {
        phase2Output('ttsSaveResult', '❌ ' + (r.data.detail || 'Error'));
    }
}

// ── Audio Library ──
async function audioLibBrowse() {
    const path = document.getElementById('audioLibPath').value.trim() || '~/Music';
    const recursive = document.getElementById('audioLibRecursive').checked;
    const include_video = document.getElementById('audioLibIncVideo').checked;

    const container = document.getElementById('audioLibList');
    container.innerHTML = '<p style="color:var(--text-muted);padding:1rem">Searching...</p>';
    document.getElementById('audioInfoPanel').style.display = 'none';

    const r = await apiFetch('/api/voice/list-audio', {
        method: 'POST',
        body: JSON.stringify({ path, recursive, include_video, include_audio: true })
    });

    if (r.ok) {
        const files = r.data.files || [];
        if (!files.length) {
            container.innerHTML = '<p style="color:var(--text-muted);padding:1rem">No media files found.</p>';
            return;
        }

        container.innerHTML = files.map(f => {
            const sizeMB = (f.size / 1024 / 1024).toFixed(1);
            const icon = f.type === 'video' ? '🎬' : '🎵';
            return `
                <div class="voice-lib-item" data-audio-path="${escapeAttr(f.path)}">
                    <div class="vli-title" title="${escapeAttr(f.name)}">${icon} ${escapeHtml(f.name)}</div>
                    <div class="vli-meta">${sizeMB} MB • ${escapeHtml(f.modified.split('T')[0])}</div>
                </div>
            `;
        }).join('');
        container.querySelectorAll('.voice-lib-item[data-audio-path]').forEach(el => {
            el.addEventListener('click', () => audioLibInfo(el.dataset.audioPath));
        });
    } else {
        container.innerHTML = `<p style="color:var(--danger);padding:1rem">${escapeHtml(r.data.detail || 'Error')}</p>`;
    }
}

async function audioLibInfo(filePath) {
    document.getElementById('audioInfoPanel').style.display = 'block';
    const content = document.getElementById('audioInfoContent');
    content.innerHTML = '<p style="color:var(--text-muted);font-size:0.85rem">Loading metadata...</p>';

    const r = await apiFetch('/api/voice/audio-info', {
        method: 'POST',
        body: JSON.stringify({ path: filePath })
    });

    if (r.ok) {
        const d = r.data;
        const dur = d.duration_seconds ? `${Math.floor(d.duration_seconds / 60)}:${String(Math.floor(d.duration_seconds % 60)).padStart(2, '0')}` : '?';
        const sizeMB = d.size_bytes ? (d.size_bytes / 1024 / 1024).toFixed(2) : '?';

        // Tags
        let tagsHtml = '';
        if (d.tags && Object.keys(d.tags).length) {
            tagsHtml = '<div style="margin-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:8px">';
            for (const [k, v] of Object.entries(d.tags)) {
                tagsHtml += `<div><span style="color:var(--text-muted);font-size:0.75rem;text-transform:uppercase">${escapeHtml(k)}</span><br><span style="font-size:0.85rem">${escapeHtml(v)}</span></div>`;
            }
            tagsHtml += '</div>';
        }

        // Streams
        let streamsHtml = '';
        if (d.audio_streams && d.audio_streams.length) {
            streamsHtml += `<div style="margin-top:8px;font-size:0.8rem;color:var(--cyan-soft)">Audio: ${d.audio_streams.map(s => `${escapeHtml(s.codec)} (${escapeHtml(String(s.sample_rate || '?'))}Hz, ${escapeHtml(String(s.channels || '?'))}ch)`).join(' | ')}</div>`;
        }
        if (d.video_streams && d.video_streams.length) {
            streamsHtml += `<div style="margin-top:4px;font-size:0.8rem;color:var(--purple)">Video: ${d.video_streams.map(s => `${escapeHtml(s.codec)} (${escapeHtml(String(s.width))}x${escapeHtml(String(s.height))}, ${escapeHtml(String(s.fps || '?'))}fps)`).join(' | ')}</div>`;
        }

        content.innerHTML = `
            <div style="font-weight:600;font-size:1rem;color:var(--ice);word-break:break-all">${escapeHtml(d.filename)}</div>
            <div style="font-family:var(--mono);font-size:0.8rem;color:var(--text-secondary);margin-top:4px">
                ${dur} • ${sizeMB} MB • ${escapeHtml(d.format || '?')} • ${d.bitrate_kbps ? escapeHtml(String(d.bitrate_kbps)) + ' kbps' : ''}
            </div>
            ${streamsHtml}
            ${tagsHtml}
            <input type="hidden" id="audioInfoPath" value="${escapeAttr(d.path)}">
        `;
    } else {
        content.innerHTML = `<p style="color:var(--danger);font-size:0.85rem">${escapeHtml(r.data.detail || 'Error loading metadata')}</p>`;
    }
}

function audioInfoTranscribe() {
    const path = document.getElementById('audioInfoPath')?.value;
    if (path) {
        document.getElementById('voiceFilePath').value = path;
        document.getElementById('voiceTabs').querySelectorAll('.phase2-tab')[0].click();
        voiceTranscribeFile();
    }
}

function audioInfoSpeak() {
    const text = document.getElementById('audioInfoContent')?.innerText;
    if (text) {
        document.getElementById('ttsSpeakText').value = "Metadata details:\n" + text;
        document.getElementById('voiceTabs').querySelectorAll('.phase2-tab')[2].click();
        ttsSpeak();
    }
}

