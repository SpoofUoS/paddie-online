import { loadPyodide } from "./runtime/pyodide.mjs";

let runtime;
let dispatch;
let initialization;
let queue = Promise.resolve();

function status(text) {
  self.postMessage({ status: text });
}

async function initialize() {
  if (initialization) return initialization;
  initialization = (async () => {
    status("사진 처리 도구를 내려받고 있습니다");
    runtime = await loadPyodide({ indexURL: new URL("runtime/", import.meta.url).href });
    await runtime.loadPackage(["pillow", "pillow-heif"]);
    status("프레임과 글꼴을 준비하고 있습니다");
    const response = await fetch(new URL("processor.zip", import.meta.url));
    if (!response.ok) throw new Error("프레임 자료를 내려받지 못했습니다.");
    runtime.unpackArchive(await response.arrayBuffer(), "zip", { extractDir: "/paddie" });
    await runtime.runPythonAsync("import sys\nsys.path.insert(0, '/paddie')\nfrom web.browser_runtime import dispatch");
    dispatch = runtime.globals.get("dispatch");
    return { ready: true };
  })();
  return initialization;
}

function isAvif(buffer) {
  const bytes = new Uint8Array(buffer);
  const text = new TextDecoder("ascii").decode(bytes.subarray(0, Math.min(128, bytes.length)));
  return text.slice(4, 8) === "ftyp" && /avif|avis/.test(text.slice(8));
}

async function decodeAvif(buffer) {
  let bitmap;
  try {
    bitmap = await createImageBitmap(new Blob([buffer], { type: "image/avif" }), {
      colorSpaceConversion: "none", premultiplyAlpha: "none", imageOrientation: "from-image",
    });
    if (bitmap.width * bitmap.height > 152000000) throw new Error("이미지 해상도가 너무 큽니다.");
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) throw new Error("이미지 처리 공간을 만들지 못했습니다.");
    context.drawImage(bitmap, 0, 0);
    const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height);
    canvas.width = canvas.height = 1;
    return { pixels: pixels.data, width: bitmap.width, height: bitmap.height };
  } catch (error) {
    throw new Error(error.name === "InvalidStateError"
      ? "이 브라우저에서는 AVIF를 읽을 수 없습니다. 브라우저를 업데이트하거나 다른 형식을 사용해 주세요."
      : error.message || "AVIF를 읽을 수 없습니다.");
  } finally {
    bitmap?.close();
  }
}

async function handle(message) {
  if (!["init", "inspect", "process"].includes(message.type)) throw new Error("요청 형식이 올바르지 않습니다.");
  await initialize();
  if (message.type === "init") return { ready: true };
  if (!(message.buffer instanceof ArrayBuffer) || !message.buffer.byteLength || message.buffer.byteLength > 50 * 1024 * 1024) {
    throw new Error("이미지는 50MB 이하여야 합니다.");
  }
  const native = isAvif(message.buffer) ? await decodeAvif(message.buffer) : null;
  const result = dispatch(
    message.type, new Uint8Array(message.buffer), JSON.stringify(message.options || {}),
    native?.pixels || new Uint8Array(), native?.width || 0, native?.height || 0,
  );
  try {
    return result.toJs({ dict_converter: Object.fromEntries });
  } finally {
    result.destroy();
  }
}

self.addEventListener("message", ({ data }) => {
  queue = queue.then(async () => {
    try {
      const result = await handle(data);
      if (result.error) self.postMessage({ id: data.id, error: result.error, fatal: result.fatal });
      else {
        const transfer = result.data instanceof Uint8Array ? [result.data.buffer] : [];
        self.postMessage({ id: data.id, result }, transfer);
      }
    } catch (error) {
      const fatal = !dispatch || /memory|out of bounds|allocation|unreachable/i.test(error.message || "");
      const message = fatal
        ? "사진 처리 도구가 중지됐습니다. 다른 탭을 닫거나 더 작은 사진으로 다시 시도해 주세요."
        : error.name === "PythonError" ? "이미지를 처리하지 못했습니다. 파일과 옵션을 확인해 주세요."
        : error.message || "이미지를 처리하지 못했습니다.";
      self.postMessage({ id: data.id, error: message, fatal });
    }
  });
});
