/**
 * AEGIS Companion — Thread Drawer Rendering Controller
 */
window.AegisCompanion = window.AegisCompanion || {};

window.AegisCompanion.createDrawerController = function createDrawerController(ctx) {
  const { dom, state, actions } = ctx;
  const prefersReducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
  let lastRenderedRefs = [];
  let stickToBottom = true;

  dom.drawerMessages?.addEventListener("scroll", () => {
    const el = dom.drawerMessages;
    stickToBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 80;
  }, { passive: true });

  function scrollDrawerToBottom(force = false) {
    if (!force && !stickToBottom) return;
    requestAnimationFrame(() => {
      const el = dom.drawerMessages;
      if (!el) return;
      el.scrollTo({
        top: el.scrollHeight,
        behavior: prefersReducedMotion ? "auto" : "smooth",
      });
    });
  }

  function buildMessageEl(m, staggerMs = 0) {
    const div = document.createElement("div");
    if (m.kind === "user") {
      div.className = "d-msg user d-msg-enter";
      div.textContent = m.text;
    } else if (m.kind === "agent") {
      div.className = `d-msg agent d-msg-enter${m.streaming ? " d-msg-streaming" : ""}`;
      div.textContent = m.text;
    } else if (m.kind === "plan") {
      div.className = "d-msg plan d-msg-enter";
      const head = document.createElement("div");
      head.className = "d-msg-head";
      const headLabel = document.createElement("span");
      headLabel.textContent = `PLAN · ${(m.plan?.max_risk_tier || "read_only").toUpperCase()}`;
      head.appendChild(headLabel);
      const bodyTxt = document.createElement("div");
      bodyTxt.textContent = m.plan?.summary || m.plan?.goal || "";
      div.append(head, bodyTxt);

      const ul = document.createElement("ol");
      ul.className = "d-step-list";
      for (const s of (m.plan?.steps || []).slice(0, 6)) {
        const li = document.createElement("li");
        li.textContent = s.description || s.tool;
        ul.appendChild(li);
      }
      div.appendChild(ul);

      const btnRow = document.createElement("div");
      btnRow.className = "d-btn-row";
      const aBtn = document.createElement("button");
      aBtn.className = "d-btn primary";
      aBtn.textContent = "Approve";
      aBtn.onclick = () => actions.approveTask(m.taskId);
      const rBtn = document.createElement("button");
      rBtn.className = "d-btn";
      rBtn.textContent = "Reject";
      rBtn.onclick = () => actions.rejectTask(m.taskId);
      btnRow.append(aBtn, rBtn);
      div.appendChild(btnRow);
    } else if (m.kind === "report") {
      div.className = "d-msg agent d-msg-enter";
      const head = document.createElement("div");
      head.className = "d-msg-head";
      const headLabel = document.createElement("span");
      headLabel.textContent = `REPORT · ${(m.report?.status || "done").toUpperCase()}`;
      head.appendChild(headLabel);
      const txt = document.createElement("div");
      txt.textContent = m.report?.synthesis?.summary || `Completed ${m.report?.completed_steps || 0} steps.`;
      div.append(head, txt);
      if ((m.report?.reversible_steps || 0) > 0) {
        const row = document.createElement("div");
        row.className = "d-btn-row";
        const uBtn = document.createElement("button");
        uBtn.className = "d-btn";
        uBtn.textContent = "Undo";
        uBtn.onclick = () => actions.undoTask(m.taskId);
        row.appendChild(uBtn);
        div.appendChild(row);
      }
    }
    if (staggerMs > 0) {
      div.style.setProperty("--stagger-delay", `${staggerMs}ms`);
    }
    return div;
  }

  function renderMessages() {
    const visible = state.messages.slice(-40);
    if (!visible.length) {
      lastRenderedRefs = [];
      dom.drawerMessages.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "d-msg agent d-msg-enter";
      empty.textContent = "Standing by. Say your wake word, tap the mic, or type below.";
      dom.drawerMessages.appendChild(empty);
      return;
    }

    // Fast path: if prefix matches and only new messages or streaming text changed, update incrementally
    const prefixMatches = lastRenderedRefs.length > 0
      && visible.length >= lastRenderedRefs.length
      && lastRenderedRefs.every((ref, i) => visible[i] === ref);

    if (prefixMatches && dom.drawerMessages.children.length === lastRenderedRefs.length) {
      const lastIdx = lastRenderedRefs.length - 1;
      const lastMsg = visible[lastIdx];
      const lastNode = dom.drawerMessages.children[lastIdx];
      if (lastMsg?.kind === "agent" && lastNode) {
        if (lastNode.textContent !== lastMsg.text) {
          lastNode.textContent = lastMsg.text;
        }
        lastNode.classList.toggle("d-msg-streaming", Boolean(lastMsg.streaming));
      }
      for (let i = lastRenderedRefs.length; i < visible.length; i++) {
        const stagger = (visible.length - lastRenderedRefs.length) > 1 ? Math.min(i - lastRenderedRefs.length, 6) * 32 : 0;
        dom.drawerMessages.appendChild(buildMessageEl(visible[i], stagger));
      }
      const hadNewMessages = visible.length > lastRenderedRefs.length;
      lastRenderedRefs = visible.slice();
      scrollDrawerToBottom(hadNewMessages);
      return;
    }

    dom.drawerMessages.innerHTML = "";
    const batchBase = Math.max(0, visible.length - 6);
    visible.forEach((m, idx) => {
      const stagger = idx >= batchBase ? (idx - batchBase) * 30 : 0;
      dom.drawerMessages.appendChild(buildMessageEl(m, stagger));
    });
    lastRenderedRefs = visible.slice();
    scrollDrawerToBottom(true);
  }

  return {
    renderMessages,
    scrollDrawerToBottom,
  };
};
