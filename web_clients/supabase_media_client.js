/**
 * Browser-safe Supabase & Hybrid Media Client for AI Software House Websites
 * (Desi Hood Cars, Shining Stars Pre School, and future managed websites).
 *
 * SECURITY:
 * - Uses ONLY public Supabase URL, public Anon Key, and the signed-in user's JWT.
 * - NEVER embed privileged server-side keys in frontend JavaScript.
 * - Supports both CLOUD MODE (short-lived signed delivery URLs + responsive srcset)
 *   and LOCAL MODE (authenticated /api/media/:id/content proxy without filesystem paths).
 */

(function (globalScope) {
  "use strict";

  const ALLOWED_MIME_TYPES = new Set([
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
  ]);
  const DEFAULT_MAX_BYTES = 10 * 1024 * 1024;

  function validateClientFile(file, maxBytes = DEFAULT_MAX_BYTES) {
    if (!file) {
      throw new Error("No file selected.");
    }
    if (!ALLOWED_MIME_TYPES.has((file.type || "").toLowerCase())) {
      throw new Error(`Unsupported file type: ${file.type || "unknown"}`);
    }
    if (!file.size || file.size <= 0 || file.size > maxBytes) {
      throw new Error(`File size must be between 1 byte and ${maxBytes} bytes.`);
    }
  }

  class HybridWebsiteMediaClient {
    constructor({
      siteSlug,
      supabaseUrl = "",
      supabaseAnonKey = "",
      apiBaseUrl = "",
      displayMode = "cloud",
      getAccessToken = async () => "",
    }) {
      if (!siteSlug) {
        throw new Error("siteSlug is required for website data isolation.");
      }
      this.siteSlug = siteSlug;
      this.supabaseUrl = String(supabaseUrl || "").replace(/\/+$/, "");
      this.supabaseAnonKey = String(supabaseAnonKey || "");
      this.apiBaseUrl = String(apiBaseUrl || "").replace(/\/+$/, "");
      this.displayMode = displayMode === "local" ? "local" : "cloud";
      this.getAccessToken = getAccessToken;
    }

    async _authHeaders(extra = {}) {
      const token = await this.getAccessToken();
      if (!token) {
        throw new Error("Authenticated user session is required.");
      }
      const headers = {
        Authorization: `Bearer ${token}`,
        "X-Site-Slug": this.siteSlug,
        ...extra,
      };
      if (this.supabaseAnonKey) {
        headers.apikey = this.supabaseAnonKey;
      }
      return headers;
    }

    async uploadPhoto(file, { customerId = null, isSensitiveMedical = false } = {}) {
      validateClientFile(file);
      const formData = new FormData();
      formData.append("file", file);
      formData.append("site_slug", this.siteSlug);
      if (customerId) formData.append("customer_id", customerId);
      if (isSensitiveMedical) formData.append("is_sensitive_medical", "true");

      const headers = await this._authHeaders();
      const response = await fetch(`${this.apiBaseUrl}/api/media/upload`, {
        method: "POST",
        headers,
        body: formData,
      });
      if (!response.ok) {
        const err = await response.text();
        throw new Error(`Upload failed (${response.status}): ${err}`);
      }
      return response.json();
    }

    async getMediaDisplayDescriptor(mediaFileId, mode = this.displayMode) {
      const headers = await this._authHeaders();
      const qs = new URLSearchParams({ mode, site_slug: this.siteSlug });
      const response = await fetch(
        `${this.apiBaseUrl}/api/media/${encodeURIComponent(mediaFileId)}/descriptor?${qs}`,
        { method: "GET", headers }
      );
      if (!response.ok) {
        throw new Error(`Failed to resolve media descriptor (${response.status}).`);
      }
      return response.json();
    }

    applyResponsiveImage(imgElement, descriptor) {
      if (!imgElement || !descriptor || !descriptor.url) {
        return;
      }
      imgElement.loading = "lazy";
      imgElement.decoding = "async";
      imgElement.alt = descriptor.original_filename || "Website media";
      imgElement.src = descriptor.url;
      if (Array.isArray(descriptor.srcset) && descriptor.srcset.length > 0) {
        imgElement.srcset = descriptor.srcset
          .map((item) => `${item.url} ${item.width}w`)
          .join(", ");
        imgElement.sizes = "(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw";
      }
    }
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { HybridWebsiteMediaClient, validateClientFile };
  } else {
    globalScope.HybridWebsiteMediaClient = HybridWebsiteMediaClient;
    globalScope.validateClientFile = validateClientFile;
  }
})(typeof window !== "undefined" ? window : globalThis);
