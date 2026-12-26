const $ = (selector) => document.querySelector(selector);
const state = { files: [], selected: null, mode: "frame", busy: false, mediaKind: null, equipment: [] };
const MAX_FILES = 20;
const MAX_BYTES = 50 * 1024 * 1024;
const WEBP_SIZE_LIMITS_MB = [1, 2, 3, 5, 10, 15, 20, 30, 40, 50];
const EQUIPMENT_PHOTOS_ENABLED = false;
let toastTimer;
let cancelRequested = false;

function toast(message, error = false) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.toggle("error", error);
  element.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("visible"), 4200);
}

function readableSize(bytes) {
  return bytes >= 1024 * 1024
    ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
    : `${Math.ceil(bytes / 1024)} KB`;
}

function outputName(item) {
  const base =
    item.file.name
      .replace(/\\/g, "/")
      .split("/")
      .pop()
      .replace(/\.[^.]+$/, "")
      .replace(/[<>:"|?*\x00-\x1f]/g, "_") || "photo";
  return `${base}${state.mode === "frame" ? "-frame" : ""}.${item.extension}`;
}

function clearResult(item) {
  if (item.resultUrl) URL.revokeObjectURL(item.resultUrl);
  item.resultUrl = null;
  item.resultBlob = null;
  item.extension = null;
  item.status = "pending";
  item.error = "";
}

function invalidateResults() {
  if (state.busy) return;
  renderNameFields();
  if (!state.files.some((item) => item.resultBlob || item.status === "error")) return;
  state.files.forEach(clearResult);
  render();
}

function addFiles(files) {
  if (state.busy) return;
  let rejected = 0;
  for (const file of files) {
    const validType = /\.(jpe?g|png|tiff?|webp|heic|heif|hif|avif)$/i.test(file.name);
    const duplicate = state.files.some(
      (item) =>
        item.file.name === file.name &&
        item.file.size === file.size &&
        item.file.lastModified === file.lastModified,
    );
    if (!validType || file.size === 0 || file.size > MAX_BYTES || state.files.length >= MAX_FILES) {
      rejected++;
      continue;
    }
    if (duplicate) continue;
    const item = {
      file,
      sourceUrl: URL.createObjectURL(file),
      resultUrl: null,
      resultBlob: null,
      extension: null,
      status: "pending",
      error: "",
      dimensions: "",
      inspection: null,
      inspecting: false,
      media: { camera: null, lens: null },
      mediaDisabled: { camera: false, lens: false },
      names: { camera: "", lens: "" },
    };
    state.files.push(item);
    state.selected ??= item;
  }
  if (rejected)
    toast(
      `${rejected}개 파일을 추가하지 못했습니다. 형식, 50MB 제한, 20장 제한을 확인해 주세요.`,
      true,
    );
  render();
  if (state.selected && !state.selected.inspection && !state.selected.inspecting) inspectFile(state.selected);
}

function selectFile(item) {
  state.selected = item;
  render();
  if (item && !item.inspection && !item.inspecting) inspectFile(item);
}

function removeFile(item) {
  if (state.busy) return;
  URL.revokeObjectURL(item.sourceUrl);
  if (item.resultUrl) URL.revokeObjectURL(item.resultUrl);
  state.files = state.files.filter((candidate) => candidate !== item);
  if (state.selected === item) selectFile(state.files[0] ?? null);
  else render();
}

function renderList() {
  const list = $("#file-list");
  list.replaceChildren();
  if (!state.files.length) {
    const empty = document.createElement("div");
    empty.className = "empty-list";
    empty.textContent = "선택한 사진이 여기에 표시됩니다.";
    list.append(empty);
    return;
  }
  for (const item of state.files) {
    const row = document.createElement("div");
    row.className = `file-row${item === state.selected ? " selected" : ""}`;
    row.tabIndex = 0;
    row.setAttribute("role", "button");
    row.setAttribute("aria-label", `${item.file.name} 미리보기`);
    row.addEventListener("click", () => {
      selectFile(item);
    });
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectFile(item);
      }
    });
    const thumb = document.createElement("img");
    thumb.className = "file-thumb";
    thumb.src = item.resultUrl ?? item.sourceUrl;
    thumb.alt = "";
    thumb.onerror = () => {
      if (!thumb.isConnected) return;
      const fallback = document.createElement("span");
      fallback.className = "file-thumb file-thumb-fallback";
      fallback.textContent = /\.(heic|heif|hif)$/i.test(item.file.name)
        ? "HEIF" : /\.avif$/i.test(item.file.name) ? "AVIF" : "IMG";
      thumb.replaceWith(fallback);
    };
    const info = document.createElement("div");
    info.className = "file-info";
    const name = document.createElement("strong");
    name.textContent = item.file.name;
    const size = document.createElement("small");
    size.textContent = readableSize(item.file.size);
    info.append(name, size);
    const status = document.createElement("span");
    status.className = `file-status${item.status === "ready" ? " ready" : item.status === "error" ? " error" : ""}`;
    status.textContent = { pending: "대기", working: "처리 중…", ready: "완료", error: "오류" }[
      item.status
    ];
    row.append(thumb, info, status);
    if (item.resultBlob) {
      const download = document.createElement("button");
      download.className = "download-button";
      download.type = "button";
      download.textContent = "저장";
      download.setAttribute("aria-label", `${outputName(item)} 저장`);
      download.addEventListener("click", (event) => {
        event.stopPropagation();
        downloadBlob(item.resultBlob, outputName(item));
      });
      row.append(download);
    }
    const remove = document.createElement("button");
    remove.className = "remove-button";
    remove.type = "button";
    remove.textContent = "×";
    remove.disabled = state.busy;
    remove.setAttribute("aria-label", `${item.file.name} 제거`);
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      removeFile(item);
    });
    row.append(remove);
    list.append(row);
  }
}

function renderPreview() {
  const panel = $("#preview-panel");
  panel.replaceChildren();
  const item = state.selected;
  if (!item) {
    const empty = document.createElement("div");
    empty.className = "preview-empty";
    empty.innerHTML = '<div class="preview-symbol">✳</div><span>여기에 사진이 나타납니다</span>';
    panel.append(empty);
    $("#preview-name").textContent = "아직 선택한 사진이 없습니다";
    $("#preview-size").textContent = "";
    $("#preview-caption").textContent = "사진을 선택해 주세요";
    return;
  }
  const image = document.createElement("img");
  image.src = item.resultUrl ?? item.sourceUrl;
  image.alt = `${item.file.name} ${item.resultUrl ? "처리 결과" : "원본"} 미리보기`;
  image.onerror = () => {
    if (!panel.contains(image)) return;
    panel.replaceChildren();
    const message = document.createElement("div");
    message.className = "preview-empty";
    message.textContent = "이 파일의 미리보기는 변환 후 표시됩니다.";
    panel.append(message);
  };
  panel.append(image);
  $("#preview-name").textContent = item.resultUrl ? outputName(item) : item.file.name;
  $("#preview-size").textContent = item.resultBlob
    ? `${item.dimensions} · ${readableSize(item.resultBlob.size)}`
    : readableSize(item.file.size);
  $("#preview-caption").textContent = item.resultUrl ? "처리 결과" : "원본 사진";
}

function renderActions() {
  const ready = state.files.filter((item) => item.resultBlob);
  $("#file-count").textContent = state.files.length;
  $("#clear-button").disabled = !state.files.length || state.busy;
  $("#process-button").disabled = !state.files.length || state.busy;
  document
    .querySelectorAll(
      ".settings-card input, .settings-card select, .settings-card textarea, .mode-button",
    )
    .forEach((control) => (control.disabled = state.busy));
  $("#process-button span:first-child").textContent = state.busy
    ? "처리 중…"
    : ready.length === state.files.length && ready.length
      ? "다시 작업"
      : "작업 시작";
  $("#download-all").classList.toggle("hidden", ready.length < 2);
  $("#download-all").disabled = state.busy;
  $("#cancel-button")?.classList.toggle("hidden", !state.busy);
  $("#action-title").textContent = state.busy
    ? "사진을 처리하고 있습니다"
    : ready.length
      ? `${ready.length}장의 결과가 준비됐습니다`
      : state.files.length
        ? `${state.files.length}장의 사진이 준비됐습니다`
        : "사진을 추가해 주세요";
  $("#action-subtitle").textContent = state.busy
    ? "잠시만 기다려 주세요."
    : ready.length
      ? "각 파일을 저장하거나 ZIP으로 받을 수 있습니다."
      : "선택한 사진을 한 번에 처리할 수 있습니다.";
}

function render() {
  renderList();
  renderPreview();
  renderEquipment();
  renderActions();
  renderNameFields();
}

function setMode(mode) {
  if (state.busy || state.mode === mode) return;
  state.mode = mode;
  document.querySelectorAll(".mode-button").forEach((button) => {
    const active = button.dataset.mode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  $("#frame-options").classList.toggle("hidden", mode !== "frame");
  $("#mode-title").textContent = mode === "webp" ? "WebP 변환" : "EXIF 프레임";
  $("#mode-description").textContent =
    mode === "webp"
      ? "최대 용량과 해상도를 선택해 WebP로 저장합니다."
      : "프레임을 만든 뒤 WebP로 바로 저장합니다.";
  updateQualityControls();
  invalidateResults();
}

function options() {
  return {
    mode: state.mode,
    quality: Number($("#frame-quality").value),
    size_limit_mb: WEBP_SIZE_LIMITS_MB[Number($("#webp-size-limit").value)],
    lossless: $("#lossless").checked,
    exact: state.mode === "webp" && $("#exact").checked,
    resize: $("#resolution-mode").value === "long",
    resize_axis: "long",
    resize_size: Number($("#resize-size").value),
    keep_exif: $("#keep-exif").checked,
    keep_icc: $("#keep-icc").checked,
    frame_layout: $("#frame-layout").value,
    format: $("#frame-format").value,
    align: $("#frame-align").value,
    background: $("#background").value,
    foreground: $("#foreground").value,
    caption: $("#frame-caption").value,
    logo: $("#logo-select").value,
    metrics_style: $("#metrics-style").value,
    name_style: $("#name-style").value,
  };
}

async function inspectFile(item) {
  item.inspecting = true;
  try {
    const inspection = await PaddieAPI.inspect(item.file);
    if (state.files.includes(item)) {
      item.inspection = inspection;
      item.inspecting = false;
      for (const kind of ["camera", "lens"]) {
        if (!item.media[kind] && !item.mediaDisabled[kind]) {
          item.media = { ...item.media, [kind]: inspection[`${kind}_asset`] };
        }
      }
      if (state.selected === item) {
        renderEquipment();
        renderNameFields();
      }
    }
  } catch {
    if (state.files.includes(item)) {
      item.inspection = null;
      item.inspecting = false;
      if (state.selected === item) {
        renderEquipment();
        renderNameFields();
      }
    }
  }
}

function renderEquipment() {
  if (!EQUIPMENT_PHOTOS_ENABLED) return;
  const item = state.selected;
  for (const kind of ["camera", "lens"]) {
    const box = $(`#equipment-${kind}`);
    box.replaceChildren();
    const heading = document.createElement("strong");
    heading.textContent = kind === "camera" ? "카메라" : "렌즈";
    const asset = item?.media[kind];
    const detected = kind === "camera" ? item?.inspection?.body : item?.inspection?.lens;
    const detail = document.createElement("span");
    detail.textContent = asset?.name || asset?.title?.replace(/^File:/, "") || detected || "모델 정보 없음";
    const text = document.createElement("div");
    text.append(heading, detail);
    if (asset) {
      const image = document.createElement("img");
      image.src = asset.thumb;
      image.alt = "";
      box.append(image);
    }
    box.append(text);
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = asset ? "변경" : "찾기";
    button.disabled = !item || state.busy;
    button.addEventListener("click", () => openMediaSearch(kind));
    box.append(button);
    if (asset) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "제거";
      remove.disabled = state.busy;
      remove.addEventListener("click", () => {
        item.media = { ...item.media, [kind]: null };
        item.mediaDisabled = { ...item.mediaDisabled, [kind]: true };
        invalidateResults();
      });
      box.append(remove);
    }
  }
  const note = $("#equipment-note");
  note.textContent = !item
    ? "사진을 선택하면 보유한 장비 사진을 EXIF에 맞춰 표시합니다."
    : !item.inspection
      ? "촬영 정보를 읽는 중입니다."
      : item.inspection.has_exif
      ? `인식: ${item.inspection.body || "카메라 미상"}${item.inspection.lens ? ` · ${item.inspection.lens}` : ""}`
      : "EXIF 정보가 없으면 장비명을 직접 검색하세요.";
}

function renderNameFields() {
  const nickname = $("#name-style").value === "nickname";
  $("#alias-fields").classList.toggle("hidden", !nickname);
  $("#alias-note").classList.toggle("hidden", !nickname);
  for (const kind of ["camera", "lens"]) {
    const input = $(`#${kind}-alias`);
    const value = state.selected?.names[kind] || "";
    if (input.value !== value) input.value = value;
    input.placeholder = state.selected?.inspection?.[`${kind}_nickname`] || "직접 입력";
    input.disabled = state.busy || !state.selected;
  }
}

function openMediaSearch(kind) {
  if (!state.selected || state.busy) return;
  state.mediaKind = kind;
  $("#media-title").textContent = `${kind === "camera" ? "카메라" : "렌즈"} 사진 찾기`;
  const inspection = state.selected.inspection;
  const make = inspection?.make || "";
  $("#media-query").value = kind === "camera"
    ? `${make} ${inspection?.body_raw || inspection?.body || ""}`.trim()
    : `${inspection?.lens_make || make} ${inspection?.lens || ""}`
        .replace(/\b(FE|EF|RF|AF-S|AF)\s+/gi, " ")
        .replace(/\bF(?=\d)/gi, "")
        .replace(/\s+/g, " ")
        .trim();
  renderLocalMedia();
  $("#media-results").textContent = "모델명을 검색해 다른 사진을 찾을 수 있습니다.";
  $("#media-dialog").showModal();
  $("#media-query").focus();
}

function mediaCard(asset) {
  const card = document.createElement("article");
  card.className = "media-result";
  const image = document.createElement("img");
  image.src = asset.thumb;
  image.alt = asset.name || asset.title.replace(/^File:/, "");
  image.loading = "lazy";
  const info = document.createElement("div");
  const title = document.createElement("strong");
  title.textContent = asset.name || asset.title.replace(/^File:/, "");
  const credit = document.createElement("small");
  credit.textContent = `${asset.artist ? `${asset.artist} · ` : ""}${asset.license}`;
  const source = document.createElement("a");
  source.href = asset.source;
  source.target = "_blank";
  source.rel = "noopener noreferrer";
  source.textContent = "출처 · 라이선스 확인 ↗";
  info.append(title, credit, source);
  const choose = document.createElement("button");
  choose.type = "button";
  choose.textContent = "사용";
  choose.addEventListener("click", () => {
    state.selected.media = { ...state.selected.media, [state.mediaKind]: asset };
    state.selected.mediaDisabled = { ...state.selected.mediaDisabled, [state.mediaKind]: false };
    $("#media-dialog").close();
    invalidateResults();
  });
  card.append(image, info, choose);
  return card;
}

function renderLocalMedia() {
  const box = $("#media-local");
  box.replaceChildren();
  const items = state.equipment.filter((asset) => asset.kind === state.mediaKind);
  if (!items.length) {
    box.textContent = "모아둔 사진이 없습니다. Commons에서 검색해 보세요.";
    return;
  }
  items.forEach((asset) => box.append(mediaCard(asset)));
}

async function searchMedia(event) {
  event.preventDefault();
  const query = $("#media-query").value.trim();
  if (query.length < 2 || query.length > 80) {
    $("#media-results").textContent = "검색어는 2~80자로 입력해 주세요.";
    return;
  }
  const results = $("#media-results");
  results.textContent = "검색 중…";
  try {
    const data = await PaddieAPI.search(query);
    results.replaceChildren();
    if (data.length) data.forEach((asset) => results.append(mediaCard(asset)));
    else results.textContent = "사용 가능한 사진을 찾지 못했습니다. 검색어를 바꿔 보세요.";
  } catch (error) {
    results.textContent = error.message || "검색에 실패했습니다.";
  }
}

async function loadBrands() {
  try {
    for (const brand of await PaddieAPI.brands()) {
      const option = document.createElement("option");
      option.value = brand.id;
      option.textContent = brand.name;
      $("#logo-select").append(option);
    }
  } catch {
    toast("제조사 로고 목록을 읽지 못했습니다.", true);
  }
}

async function loadEquipment() {
  try {
    state.equipment = await PaddieAPI.equipment();
    if ($("#media-dialog").open) renderLocalMedia();
  } catch {
    state.equipment = [];
  }
}

function validSettings(settings) {
  if (
    settings.resize &&
    (!Number.isInteger(settings.resize_size) ||
      settings.resize_size < 64 ||
      settings.resize_size > 12000)
  ) {
    toast("리사이즈 크기는 64~12000px로 입력해 주세요.", true);
    $("#resize-size").focus();
    return false;
  }
  if (settings.caption.length > 400) {
    toast("표시할 문구는 400자 이하여야 합니다.", true);
    $("#frame-caption").focus();
    return false;
  }
  return true;
}

async function processItem(item, settings) {
  item.status = "working";
  state.selected = item;
  render();
  try {
    const result = await PaddieAPI.process(item.file, {
      ...settings,
      camera_alias: item.names.camera,
      lens_alias: item.names.lens,
      equipment_camera: "none",
      equipment_lens: "none",
    });
    item.resultBlob = result.blob;
    item.resultUrl = URL.createObjectURL(item.resultBlob);
    item.extension = result.extension;
    item.dimensions = `${result.width} × ${result.height}px`;
    item.status = "ready";
  } catch (error) {
    item.status = cancelRequested ? "pending" : "error";
    item.error = cancelRequested ? "" : error.message;
  }
  render();
}

async function processAll() {
  if (state.busy || !state.files.length) return;
  const settings = options();
  if (!validSettings(settings)) return;
  state.busy = true;
  cancelRequested = false;
  state.files.forEach(clearResult);
  render();
  for (const item of state.files) {
    if (cancelRequested) break;
    await processItem(item, settings);
  }
  state.busy = false;
  render();
  if (!cancelRequested && state.selected && !state.selected.inspection && !state.selected.inspecting) inspectFile(state.selected);
  const failures = state.files.filter((item) => item.status === "error");
  toast(
    cancelRequested ? "작업을 중지했습니다." : failures.length
      ? `${failures.length}개 파일을 처리하지 못했습니다. ${failures[0].error}`
      : `${state.files.length}개 파일의 작업이 끝났습니다.`,
    !!failures.length,
  );
}

function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

const crcTable = Array.from({ length: 256 }, (_, index) => {
  let value = index;
  for (let bit = 0; bit < 8; bit++) value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  return value >>> 0;
});

function crc32(bytes) {
  let value = 0xffffffff;
  for (const byte of bytes) value = crcTable[(value ^ byte) & 255] ^ (value >>> 8);
  return (value ^ 0xffffffff) >>> 0;
}

async function makeZip(items) {
  const encoder = new TextEncoder();
  const chunks = [];
  const directory = [];
  let offset = 0;
  for (const item of items) {
    const name = encoder.encode(outputName(item));
    const bytes = new Uint8Array(await item.resultBlob.arrayBuffer());
    const crc = crc32(bytes);
    const local = new Uint8Array(30 + name.length);
    const view = new DataView(local.buffer);
    view.setUint32(0, 0x04034b50, true);
    view.setUint16(4, 20, true);
    view.setUint16(6, 0x0800, true);
    view.setUint32(14, crc, true);
    view.setUint32(18, bytes.length, true);
    view.setUint32(22, bytes.length, true);
    view.setUint16(26, name.length, true);
    local.set(name, 30);
    chunks.push(local, bytes);
    const central = new Uint8Array(46 + name.length);
    const record = new DataView(central.buffer);
    record.setUint32(0, 0x02014b50, true);
    record.setUint16(4, 20, true);
    record.setUint16(6, 20, true);
    record.setUint16(8, 0x0800, true);
    record.setUint32(16, crc, true);
    record.setUint32(20, bytes.length, true);
    record.setUint32(24, bytes.length, true);
    record.setUint16(28, name.length, true);
    record.setUint32(42, offset, true);
    central.set(name, 46);
    directory.push(central);
    offset += local.length + bytes.length;
  }
  const directorySize = directory.reduce((sum, part) => sum + part.length, 0);
  const end = new Uint8Array(22);
  const view = new DataView(end.buffer);
  view.setUint32(0, 0x06054b50, true);
  view.setUint16(8, items.length, true);
  view.setUint16(10, items.length, true);
  view.setUint32(12, directorySize, true);
  view.setUint32(16, offset, true);
  return new Blob([...chunks, ...directory, end], { type: "application/zip" });
}

$("#dropzone").addEventListener("click", () => $("#file-input").click());
$("#dropzone").addEventListener("keydown", (event) => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    $("#file-input").click();
  }
});
$("#dropzone").addEventListener("dragover", (event) => {
  event.preventDefault();
  $("#dropzone").classList.add("drag-over");
});
$("#dropzone").addEventListener("dragleave", () => $("#dropzone").classList.remove("drag-over"));
$("#dropzone").addEventListener("drop", (event) => {
  event.preventDefault();
  $("#dropzone").classList.remove("drag-over");
  addFiles(event.dataTransfer.files);
});
$("#file-input").addEventListener("change", (event) => {
  addFiles(event.target.files);
  event.target.value = "";
});
$("#clear-button").addEventListener("click", () => [...state.files].forEach(removeFile));
document
  .querySelectorAll(".mode-button")
  .forEach((button) => button.addEventListener("click", () => setMode(button.dataset.mode)));
$("#process-button").addEventListener("click", processAll);
$("#cancel-button")?.addEventListener("click", () => {
  cancelRequested = true;
  PaddieAPI.cancel?.();
});
$("#media-close").addEventListener("click", () => $("#media-dialog").close());
$("#media-search-form").addEventListener("submit", searchMedia);
$("#download-all").addEventListener("click", async () => {
  const items = state.files.filter((item) => item.resultBlob);
  if (items.length < 2) return;
  try {
    downloadBlob(await makeZip(items), "paddie-results.zip");
  } catch {
    toast("ZIP 파일을 만들지 못했습니다.", true);
  }
});
$("#resolution-mode").addEventListener("change", () =>
  $("#resize-fields").classList.toggle("hidden", $("#resolution-mode").value !== "long"),
);
function updateQualityControls() {
  const webp = state.mode === "webp" || $("#frame-format").value === "webp";
  $("#webp-options").classList.toggle("hidden", !webp);
  $("#frame-quality-group").classList.toggle(
    "hidden",
    state.mode !== "frame" || $("#frame-format").value !== "jpeg",
  );
  $("#exact-row").classList.toggle("hidden", state.mode !== "webp");
}
$("#frame-format").addEventListener("change", updateQualityControls);
for (const kind of ["camera", "lens"]) {
  $(`#${kind}-alias`).addEventListener("input", (event) => {
    if (!state.selected) return;
    state.selected.names = { ...state.selected.names, [kind]: event.target.value };
    invalidateResults();
  });
}
$("#frame-quality").addEventListener("input", () =>
  ($("#frame-quality-value").textContent = $("#frame-quality").value),
);
$("#webp-size-limit").addEventListener("input", () =>
  ($("#webp-size-limit-value").textContent = `${WEBP_SIZE_LIMITS_MB[Number($("#webp-size-limit").value)]} MB`),
);
document
  .querySelectorAll(".settings-card input, .settings-card select, .settings-card textarea")
  .forEach((input) => {
    input.addEventListener("change", invalidateResults);
    input.addEventListener("input", invalidateResults);
  });
render();
updateQualityControls();
loadBrands();
if (EQUIPMENT_PHOTOS_ENABLED) loadEquipment();
