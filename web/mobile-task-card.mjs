// 仅展示宿主已授权任务的最小回执；不创建配对、不执行任务。
const ID = /^[A-Za-z0-9_-]{1,64}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const LABELS = Object.freeze({
  running: "运行中",
  stopping: "正在停止",
  cancelled: "已取消",
  finished_read_only: "只读任务已完成",
  await_confirmation: "等待电脑端确认",
  incomplete: "未完成",
  clarification_required: "等待补充信息",
  unavailable: "暂不可用",
  rejected: "已拒绝",
  verify_required: "待核实",
  unknown: "状态未知",
});

// 默认隐藏。宿主确认配对后显式传入当前任务绑定及剩余有效秒数。
export function mountMobileTaskCard(root, { allowResult = false } = {}) {
  const doc = root.ownerDocument;
  const page = doc.defaultView;
  const origin = page?.location.origin ?? "";
  const labOrigin = /^http:\/\/127\.0\.0\.1:\d+$/.test(origin);
  const card = doc.createElement("section");
  card.className = "eva-mobile-task-card";
  card.hidden = true;
  card.setAttribute("aria-label", "电脑任务状态");
  const heading = doc.createElement("h2");
  heading.textContent = "电脑任务状态";
  const output = doc.createElement("p");
  output.setAttribute("role", "status");
  output.setAttribute("aria-live", "polite");
  const note = doc.createElement("p");
  note.textContent = "仅查看状态，任务确认或执行请在电脑端处理。";
  const button = doc.createElement("button");
  button.type = "button";
  button.textContent = "刷新状态";
  button.className = "eva-mobile-task-refresh";
  card.append(heading, output, note, button);
  const resultButton = doc.createElement("button");
  resultButton.type = "button";
  resultButton.className = "eva-mobile-task-refresh";
  resultButton.textContent = "查看已授权摘要";
  resultButton.hidden = true;
  const result = doc.createElement("p");
  result.setAttribute("aria-live", "polite");
  card.append(resultButton, result);
  root.append(card);

  let session = null, generation = 0, pending = null, expiry = null, poll = null, disposed = false;

  function invalidate() {
    generation++;
    pending?.abort();
    pending = null;
    clearTimeout(expiry);
    clearTimeout(poll);
    expiry = poll = null;
    session = null;
    result.textContent = "";
    resultButton.hidden = true;
  }

  function disable() {
    invalidate();
    card.hidden = true;
    output.textContent = "";
    button.disabled = true;
  }

  function expired() {
    invalidate();
    output.textContent = "配对已失效，请在电脑端重新配对。";
    button.disabled = true;
  }

  async function refresh() {
    if (!session || disposed) return;
    if (Date.now() >= session.deadline) return expired();
    const current = ++generation;
    const bound = session;
    pending?.abort();
    clearTimeout(poll);
    const controller = new AbortController();
    pending = controller;
    result.textContent = "";
    resultButton.hidden = true;
    output.textContent = "正在读取状态…";
    const timeout = setTimeout(() => controller.abort(), 10000);
    const currentTask = () => !disposed && generation === current && session === bound;
    try {
      const response = await fetch(origin + "/device/task", {
        method: "GET",
        headers: { Authorization: "Bearer " + bound.token },
        cache: "no-store", credentials: "omit", redirect: "error", mode: "same-origin",
        signal: controller.signal,
      });
      if (!currentTask()) return;
      if (Date.now() >= bound.deadline || response.status === 401 || response.status === 403) {
        return expired();
      }
      if (response.status !== 200) {
        output.textContent = "暂不可用";
        return;
      }
      const data = await response.json();
      if (!currentTask()) return;
      if (Date.now() >= bound.deadline) return expired();
      // 不接受跨任务或意外字段，绝不把进程退出等推断为完成。
      if (!data || typeof data !== "object" || Object.keys(data).length !== 2 ||
          data.runId !== bound.runId || typeof data.status !== "string" ||
          !Object.hasOwn(LABELS, data.status)) {
        output.textContent = "状态未知";
        return;
      }
      output.textContent = LABELS[data.status];
      resultButton.hidden = !(allowResult && data.status === "finished_read_only");
    } catch {
      if (currentTask()) output.textContent = "暂不可用";
    } finally {
      clearTimeout(timeout);
      if (currentTask()) {
        pending = null;
        // 仅保持当前授权下的只读状态刷新；切换或撤权会停止。
        poll = setTimeout(refresh, 5000);
      }
    }
  }

  async function showResult() {
    if (!session || disposed || resultButton.hidden) return;
    if (Date.now() >= session.deadline) return expired();
    const current = ++generation, bound = session;
    clearTimeout(poll);
    pending?.abort();
    const controller = new AbortController();
    pending = controller;
    resultButton.hidden = true;
    result.textContent = "";
    const timeout = setTimeout(() => controller.abort(), 10000);
    const currentTask = () => !disposed && generation === current && session === bound;
    try {
      const response = await fetch(origin + "/device/result", {
        method: "GET", headers: { Authorization: "Bearer " + bound.token },
        cache: "no-store", credentials: "omit", redirect: "error", mode: "same-origin",
        signal: controller.signal,
      });
      if (!currentTask()) return;
      if (Date.now() >= bound.deadline || response.status === 401 || response.status === 403) return expired();
      const data = response.status === 200 ? await response.json() : null;
      if (!currentTask()) return;
      if (Date.now() >= bound.deadline) return expired();
      if (data && Object.keys(data).length === 3 && data.runId === bound.runId &&
          data.status === "finished_read_only" && typeof data.approvedSummary === "string" &&
          new TextEncoder().encode(data.approvedSummary).length <= 1024 && data.approvedSummary.trim()) {
        result.textContent = data.approvedSummary;
      } else result.textContent = "暂无已授权摘要";
    } catch {
      if (currentTask()) result.textContent = "摘要暂不可用";
    } finally {
      clearTimeout(timeout);
      if (currentTask()) {
        pending = null;
        // Clear transient summary during the next status check (same five-second bound).
        poll = setTimeout(refresh, 5000);
      }
    }
  }

  function enable({ token, runId, expiresIn } = {}) {
    disable();
    if (disposed || !labOrigin || typeof token !== "string" || !TOKEN.test(token) ||
        typeof runId !== "string" || !ID.test(runId) ||
        !Number.isFinite(expiresIn) || expiresIn <= 0 || expiresIn > 900) return false;
    session = { token, runId, deadline: Date.now() + expiresIn * 1000 };
    card.hidden = false;
    button.disabled = false;
    expiry = setTimeout(expired, expiresIn * 1000);
    void refresh();
    return true;
  }

  button.addEventListener("click", refresh);
  resultButton.addEventListener("click", showResult);
  // 页面离开时释放凭据与状态；宿主切任务时也必须先解绑。
  page?.addEventListener("pagehide", disable);
  return Object.freeze({
    enable, disable, refresh,
    dispose() {
      disposed = true;
      disable();
      page?.removeEventListener("pagehide", disable);
      button.removeEventListener("click", refresh);
      resultButton.removeEventListener("click", showResult);
      card.remove();
    },
  });
}
