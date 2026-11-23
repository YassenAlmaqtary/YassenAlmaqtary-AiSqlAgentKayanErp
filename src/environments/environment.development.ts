export const environment = {
  production: false,
  apiUrl: '',
  sqlAgent: {
    /** Direct connection to FastAPI backend (CORS enabled) */
    baseUrl: 'http://localhost:8050/api/v1',
    healthPath: '/health',
    /** JWT ask — uses Kayian ERP Bearer token (auth interceptor). */
    askPath: '/chat',
    streamPath: '/chat/stream',
    preferStream: true,
    streamRequiresAuth: true,
    streamCumulative: true,
    askTimeoutMs: 180_000,
    /** Local: keep open unless you seed `aiAssistant.use` in the API. */
    requirePermission: false,
  },
};