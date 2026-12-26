/* Python 서버를 사용하는 화면의 입출력 경계. */
globalThis.PaddieAPI = (() => {
  function base64(buffer) {
    const bytes = new Uint8Array(buffer);
    const parts = [];
    for (let index = 0; index < bytes.length; index += 32768) {
      parts.push(String.fromCharCode(...bytes.subarray(index, index + 32768)));
    }
    return btoa(parts.join(""));
  }

  async function request(path, file, options) {
    const response = await fetch(path, file ? {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image: base64(await file.arrayBuffer()), options }),
    } : undefined);
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.error || `요청에 실패했습니다 (${response.status}).`);
    }
    return response;
  }

  return {
    inspect: async (file) => (await request("/api/inspect", file)).json(),
    brands: async () => (await request("/api/brands")).json(),
    equipment: async () => (await request("/api/equipment")).json(),
    search: async (query) => (await request(`/api/media/search?query=${encodeURIComponent(query)}`)).json(),
    async process(file, options) {
      const response = await request("/api/process", file, options);
      return {
        blob: await response.blob(),
        extension: response.headers.get("X-Image-Extension") || "webp",
        width: response.headers.get("X-Image-Width"),
        height: response.headers.get("X-Image-Height"),
      };
    },
  };
})();
