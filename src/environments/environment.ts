export const environment = {
  production: true,
  apiUrl: 'http://localhost:5000',
  sqlAgent: {
    /** Published SQL Agent (JWT /ask — same Kayian token). */
    // baseUrl: 'https://kayianagent.deliciousdemo.site',
    baseUrl: 'http://localhost:8050/api/v1',
    healthPath: '/health',
    askPath: '/chat',
    streamPath: '/chat/stream',
    preferStream: true,
    streamRequiresAuth: true,
    streamCumulative: true,
    askTimeoutMs: 180_000,
    /** Gate assistant UI by `aiAssistant.use` (super users always allowed). */
    requirePermission: true,
  },
};