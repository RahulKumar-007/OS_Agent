/**
 * AEGIS Companion — Audio, Speech Orchestration & Voice Intent Controller
 */
window.AegisCompanion = window.AegisCompanion || {};

window.AegisCompanion.createVoiceController = function createVoiceController(ctx) {
  const { API_BASE, dom, state, tts, audioStream, ui, actions } = ctx;

  function clearFollowUpTimer() {
    if (state.followUpTimer) {
      clearTimeout(state.followUpTimer);
      state.followUpTimer = null;
    }
  }

  function returnToRestingMicMode() {
    clearFollowUpTimer();
    if (state.config.activation_mode === "wake_word" && state.wakeWordEnrolled) {
      audioStream.setMode("wake_armed", state.config.whisper_model);
      ui.setVisualStatus("wake_armed", `Say "${state.wakePhrase}" or tap mic…`);
    } else if (state.config.activation_mode === "continuous") {
      audioStream.setMode("listening_command", state.config.whisper_model);
      ui.setVisualStatus("listening", "Continuous listening…");
    } else {
      audioStream.setMode("idle", state.config.whisper_model);
      ui.setVisualStatus("idle", "Tap mic or press Ctrl+Shift+Space");
    }
  }

  function openListeningWindow(seconds = null, promptHint = "Listening…") {
    clearFollowUpTimer();
    tts.stop();
    audioStream.start().then(() => {
      audioStream.setMode("listening_command", state.config.whisper_model);
      ui.setVisualStatus("listening", promptHint);
      const sec = seconds || state.config.follow_up_window_sec || 12;
      state.followUpTimer = setTimeout(() => {
        if (state.aiVisualState === "listening") {
          returnToRestingMicMode();
        }
      }, sec * 1000);
    }).catch((err) => {
      ui.setVisualStatus("idle", `Mic error: ${err.message || "unavailable"}`);
    });
  }

  async function speakText(text, { chime = null, followUpSec = null } = {}) {
    if (state.config.dnd || state.config.voice_muted) {
      return;
    }
    const prevMode = audioStream.mode;
    audioStream.setMode("idle", null, { flush: false });
    if (chime) tts.playChime(chime);
    ui.setVisualStatus("speaking", text);

    await tts.speak(text, {
      apiBase: API_BASE,
      profile: state.config.voice_profile || "jarvis",
      speed: state.config.speech_speed,
      dsp_preset: state.config.dsp_preset,
    });

    await new Promise((r) => setTimeout(r, 400));

    if (followUpSec && followUpSec > 0) {
      openListeningWindow(
        followUpSec,
        state.pendingAlert?.kind === "permission" ? "Say response…" : "Listening for follow-up…",
      );
    } else if (prevMode === "wake_armed" || (state.config.activation_mode === "wake_word" && state.wakeWordEnrolled)) {
      returnToRestingMicMode();
    } else {
      ui.setVisualStatus("idle");
    }
  }

  async function handleVoiceTranscript(text) {
    const lower = text.toLowerCase().trim();
    dom.pillSubtext.textContent = `"${text}"`;

    if (state.pendingAlert && state.pendingAlert.kind === "permission") {
      const plan = state.pendingAlert.plan || {};
      const tier = plan.max_risk_tier || "read_only";
      const isHighRisk = Boolean(plan.has_destructive_steps) || tier === "destructive" || tier === "system_mutation";

      const isReject = /\b(cancel|reject|abort|stop|no|don't|do not)\b/i.test(lower);
      const isDetails = /\b(details|explain|what files|read|steps)\b/i.test(lower);

      if (isReject) {
        tts.playChime("cancel");
        await actions.rejectTask(state.pendingAlert.taskId);
        await speakText("Cancelled.");
        return;
      }
      if (isDetails) {
        await ui.setUiState("drawer");
        const stepDesc = (plan.steps || []).map((s, i) => `Step ${i + 1}: ${s.description || s.tool}`).join(". ");
        await speakText(stepDesc || plan.summary || "No additional details.", {
          followUpSec: state.config.approval_window_sec || 15,
        });
        return;
      }

      if (isHighRisk) {
        const strongConfirm = /\b(confirm delete|confirm execution|confirm action|yes confirm|confirm permanently|confirm)\b/i.test(lower);
        const weakApprove = /\b(yes|approve|ok|okay|sure|go ahead|do it)\b/i.test(lower);
        if (strongConfirm) {
          tts.playChime("confirm");
          await actions.approveTask(state.pendingAlert.taskId);
          return;
        }
        if (weakApprove) {
          const phrase = tier === "destructive" ? "confirm delete" : "confirm execution";
          await speakText(`This is a high-risk action. Say ${phrase} or tap Approve.`, {
            followUpSec: state.config.approval_window_sec || 15,
          });
          return;
        }
      } else {
        const isApprove = /\b(approve|yes|go ahead|execute|run it|do it|confirm|sure|okay|ok)\b/i.test(lower);
        if (isApprove) {
          tts.playChime("confirm");
          await actions.approveTask(state.pendingAlert.taskId);
          return;
        }
      }
    }

    if (state.pendingAlert && state.pendingAlert.kind === "done" && state.pendingAlert.reversibleSteps > 0) {
      if (/\b(undo|revert|roll back|rollback)\b/i.test(lower)) {
        await actions.undoTask(state.pendingAlert.taskId);
        return;
      }
    }

    if (/\b(go to background|background mode|stay in background|run silently|minimize)\b/i.test(lower)) {
      await ui.setUiState("orb");
      return;
    }
    if (/\b(show reports?|open reports?|read the report|view report)\b/i.test(lower)) {
      window.aegisDesktop?.openWorkspaceView?.("reports");
      return;
    }
    if (/\b(show thinking|show progress|open live|inspect|open full app|restore app|open workspace|show main)\b/i.test(lower)) {
      window.aegisDesktop?.openWorkspaceView?.("live");
      return;
    }
    if (/\b(show thread|open thread|view chat)\b/i.test(lower)) {
      await ui.setUiState("drawer");
      returnToRestingMicMode();
      return;
    }
    if (/\b(what('s| is) running|background status|task status)\b/i.test(lower)) {
      const job = state.activeBgJob;
      if (job) {
        const pct = job.progress_total ? Math.round((job.progress_current / job.progress_total) * 100) : 0;
        await speakText(`Working on ${job.title}. Currently at ${pct} percent: ${job.current_step || "processing"}.`);
      } else {
        await speakText("No background tasks running right now.");
      }
      return;
    }

    // Detect background delegation intent (e.g., "look at the resume folder and summarize each and make a final report")
    const wantsBackground = /\b(in the background|background task|delegate|while i work|summarize each|final report|summary report|go through (?:the|my) .* folder)\b/i.test(lower)
      || (/\b(folder|directory|resumes?)\b/i.test(lower) && /\b(summari[sz]e|report|review|analy[sz]e|compare|digest)\b/i.test(lower));

    if (wantsBackground && actions.delegateBackground) {
      await actions.delegateBackground(text, { autoBackground: true });
      return;
    }

    actions.sendMessage(text);
  }

  function bindAudioCallbacks() {
    tts.onStateChange = (speaking) => {
      if (!speaking && state.aiVisualState === "speaking") {
        ui.setVisualStatus(
          state.wakeWordEnrolled && state.config.activation_mode === "wake_word" ? "wake_armed" : "idle",
        );
      }
    };

    audioStream.onLevel = ui.updateLevelRings;
    audioStream.onMessage = async (msg) => {
      if (msg.type === "wake_detected") {
        clearFollowUpTimer();
        tts.stop();
        tts.playChime("wake");
        ui.setVisualStatus("listening", `Heard "${msg.phrase}" — listening…`);
        state.followUpTimer = setTimeout(() => {
          if (state.aiVisualState === "listening") returnToRestingMicMode();
        }, 14000);
      } else if (msg.type === "transcript_final") {
        clearFollowUpTimer();
        const text = (msg.text || "").trim();
        if (!text) {
          returnToRestingMicMode();
          return;
        }
        await handleVoiceTranscript(text);
      } else if (msg.type === "speech_empty") {
        returnToRestingMicMode();
      }
    };
  }

  return {
    clearFollowUpTimer,
    returnToRestingMicMode,
    openListeningWindow,
    speakText,
    handleVoiceTranscript,
    bindAudioCallbacks,
  };
};
