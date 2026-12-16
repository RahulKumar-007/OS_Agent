/**
 * AEGIS Companion — Thread Drawer Rendering Controller
 */
window.AegisCompanion = window.AegisCompanion || {};

window.AegisCompanion.createDrawerController = function createDrawerController(ctx) {
  const { dom, state, actions } = ctx;

  function scrollDrawerToBottom() {
    requestAnimationFrame(() => {
      dom.drawerMessages.scrollTop = dom.drawerMessages.scrollHeight;
    });
  }

  function renderMessages() {
    dom.drawerMessages.innerHTML = "";
    if (!state.messages.length) {
      const empty = document.createElement("div");
      empty.className = "d-msg agent";
      empty.textContent = "Standing by. Say your wake word, tap the mic, or type below.";
      dom.drawerMessages.appendChild(empty);
      return;
    }

    for (const m of state.messages.slice(-40)) {
      const div = document.createElement("div");
      if (m.kind === "user") {
        div.className = "d-msg user";
        div.textContent = m.text;
      } else if (m.kind === "agent") {
        div.className = "d-msg agent";
        div.textContent = m.text;
      } else if (m.kind === "plan") {
        div.className = "d-msg plan";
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
        div.className = "d-msg agent";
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
      dom.drawerMessages.appendChild(div);
    }
    scrollDrawerToBottom();
  }

  return {
    renderMessages,
    scrollDrawerToBottom,
  };
};
