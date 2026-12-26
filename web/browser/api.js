/* 사진 바이트는 이 페이지의 Worker에만 전달한다. */
globalThis.PaddieAPI = (() => {
  const base = new URL(".", document.currentScript.src);
  const pending = new Map();
  let worker;
  let ready;
  let sequence = 0;

  function status(text, failed = false) {
    const label = document.querySelector("#runtime-status");
    if (label) label.textContent = text;
    document.querySelector("#runtime-retry")?.classList.toggle("hidden", !failed);
  }

  function stop(error) {
    worker?.terminate();
    worker = undefined;
    ready = undefined;
    for (const request of pending.values()) request.reject(error);
    pending.clear();
  }

  function send(type, payload = {}, transfer = []) {
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      pending.set(id, { resolve, reject });
      worker.postMessage({ id, type, ...payload }, transfer);
    });
  }

  function receive({ data }) {
    if (data.status) {
      status(data.status);
      return;
    }
    const request = pending.get(data.id);
    if (!request) return;
    pending.delete(data.id);
    if (data.error) {
      const error = new Error(data.error);
      request.reject(error);
      if (data.fatal) {
        stop(error);
        status("사진 처리 도구를 다시 준비해 주세요", true);
      }
    } else request.resolve(data.result);
  }

  function initialize() {
    if (ready) return ready;
    status("사진 처리 도구를 준비하고 있습니다");
    try {
      worker = new Worker(new URL("worker.js", base), { type: "module" });
    } catch {
      status("이 브라우저에서 사진 처리 도구를 시작할 수 없습니다", true);
      return Promise.reject(new Error("최신 브라우저에서 다시 시도해 주세요."));
    }
    worker.addEventListener("message", receive);
    worker.addEventListener("error", (event) => {
      event.preventDefault();
      stop(new Error("사진 처리 도구가 중지됐습니다. 다시 시도하거나 다른 탭을 닫아 메모리를 확보해 주세요."));
      status("사진 처리 도구를 다시 준비해 주세요", true);
    });
    const attempt = send("init");
    const timer = setTimeout(() => {
      if (ready === attempt) {
        stop(new Error("처리 도구를 내려받지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요."));
        status("사진 처리 도구를 내려받지 못했습니다", true);
      }
    }, 180000);
    ready = attempt;
    attempt.then(() => {
      clearTimeout(timer);
      status("사진은 이 기기에서 처리됩니다");
    }, () => {
      clearTimeout(timer);
      if (ready === attempt) {
        stop(new Error("사진 처리 도구를 준비하지 못했습니다. 다시 시도해 주세요."));
        status("사진 처리 도구를 다시 준비해 주세요", true);
      }
    });
    return attempt;
  }

  async function request(type, file, options = {}) {
    if (!file || !file.size || file.size > 50 * 1024 * 1024) {
      throw new Error("이미지는 50MB 이하여야 합니다.");
    }
    await initialize();
    let buffer;
    try {
      buffer = await file.arrayBuffer();
    } catch {
      throw new Error(navigator.onLine === false
        ? "이 브라우저에서 오프라인 파일 읽기에 실패했습니다. 인터넷에 연결하거나 다른 브라우저에서 다시 시도해 주세요."
        : "사진 파일을 읽지 못했습니다. 파일을 다시 선택해 주세요.");
    }
    if (!worker) throw new DOMException("작업을 중지했습니다.", "AbortError");
    return send(type, { buffer, options }, [buffer]);
  }

  const api = {
    inspect: (file) => request("inspect", file),
    async process(file, options) {
      const result = await request("process", file, options);
      const types = { jpg: "image/jpeg", png: "image/png", webp: "image/webp" };
      return { ...result, blob: new Blob([result.data], { type: types[result.extension] }) };
    },
    async brands() {
      const response = await fetch(new URL("assets/logos.json", base));
      if (!response.ok) throw new Error("제조사 목록을 읽지 못했습니다.");
      return response.json();
    },
    equipment: async () => [],
    search: async () => [],
    cancel() {
      stop(new DOMException("작업을 중지했습니다.", "AbortError"));
      status("다음 작업을 시작하면 처리 도구를 다시 준비합니다");
    },
  };
  document.querySelector("#runtime-retry")?.addEventListener("click", () => initialize().catch(() => {}));
  initialize().catch(() => {});
  return api;
})();
