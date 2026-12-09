import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL || "";

const client = axios.create({
  baseURL: `${API_URL}/api/v1`,
});

// Attach the JWT to every protected request.
client.interceptors.request.use((config) => {
  const token = localStorage.getItem("access_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// Auto-refresh expired access tokens (SimpleJWT rotation).
// Queues concurrent 401s so only one refresh request is sent.
let isRefreshing = false;
let failedQueue = [];

function processQueue(error, token = null) {
  failedQueue.forEach((prom) => {
    if (error) prom.reject(error);
    else prom.resolve(token);
  });
  failedQueue = [];
}

client.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config || {};
    const status = error.response ? error.response.status : null;
    const url = originalRequest.url || "";

    // Don't try to refresh the refresh call itself, or non-401s, or already-retried requests.
    if (
      status !== 401 ||
      originalRequest._retry ||
      url.includes("/auth/token/refresh/") ||
      url.includes("/auth/login/") ||
      url.includes("/auth/signup/")
    ) {
      return Promise.reject(error);
    }

    const refresh = localStorage.getItem("refresh_token");
    if (!refresh) {
      return Promise.reject(error);
    }

    if (isRefreshing) {
      return new Promise((resolve, reject) => {
        failedQueue.push({ resolve, reject });
      })
        .then((token) => {
          originalRequest._retry = true;
          originalRequest.headers = originalRequest.headers || {};
          originalRequest.headers.Authorization = `Bearer ${token}`;
          return client(originalRequest);
        })
        .catch((err) => Promise.reject(err));
    }

    originalRequest._retry = true;
    isRefreshing = true;

    try {
      const res = await axios.post(`${API_URL}/api/v1/auth/token/refresh/`, {
        refresh,
      });
      const newAccess = res.data.access;
      const newRefresh = res.data.refresh; // present when ROTATE_REFRESH_TOKENS=True
      localStorage.setItem("access_token", newAccess);
      if (newRefresh) localStorage.setItem("refresh_token", newRefresh);
      processQueue(null, newAccess);
      originalRequest.headers = originalRequest.headers || {};
      originalRequest.headers.Authorization = `Bearer ${newAccess}`;
      return client(originalRequest);
    } catch (refreshError) {
      processQueue(refreshError, null);
      localStorage.removeItem("access_token");
      localStorage.removeItem("refresh_token");
      localStorage.removeItem("user");
      if (typeof window !== "undefined" && !window.location.pathname.includes("/login")) {
        window.location.href = "/login";
      }
      return Promise.reject(refreshError);
    } finally {
      isRefreshing = false;
    }
  }
);

export function getErrorMessage(error, fallback = "Something went wrong. Please try again.") {
  if (error.response && error.response.data) {
    const data = error.response.data;
    if (typeof data === "string") return data;
    if (data.detail) return data.detail;
    const firstValue = Object.values(data)[0];
    if (Array.isArray(firstValue)) return firstValue[0];
    if (typeof firstValue === "string") return firstValue;
  }
  if (error.message) return error.message;
  return fallback;
}

export const api = {
  signup: (data) => client.post("/auth/signup/", data),
  login: (data) => client.post("/auth/login/", data),
  auth: {
    refresh: (refresh) => axios.post(`${API_URL}/api/v1/auth/token/refresh/`, { refresh }),
    verify: (token) => axios.post(`${API_URL}/api/v1/auth/token/verify/`, { token }),
  },

  eventTypes: {
    list: () => client.get("/event-types/"),
    create: (data) => client.post("/event-types/", data),
    update: (id, data) => client.patch(`/event-types/${id}/`, data),
    remove: (id) => client.delete(`/event-types/${id}/`),
  },

  availability: {
    list: () => client.get("/availability/"),
    create: (data) => client.post("/availability/", data),
    remove: (id) => client.delete(`/availability/${id}/`),
  },

  bookings: {
    list: () => client.get("/bookings/"),
    upcoming: () => client.get("/bookings/upcoming/"),
    cancel: (id) => client.post(`/bookings/${id}/cancel/`, {}),
  },

  calendar: {
    status: () => client.get("/calendar/status/"),
    connect: () => client.get("/calendar/connect/"),
    disconnect: () => client.post("/calendar/disconnect/"),
  },

  public: {
    eventType: (username, slug) => client.get(`/public/${username}/${slug}/`),
    availability: (username, slug, params) =>
      client.get(`/public/${username}/${slug}/availability/`, { params }),
    book: (username, slug, data) =>
      client.post(`/public/${username}/${slug}/book/`, data),
  },
};