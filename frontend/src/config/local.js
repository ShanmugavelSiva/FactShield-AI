// The sign-in cookie works only if the page and the backend have the same host name, and to a browser
// "localhost" and "127.0.0.1" are two different sites.
export const LOCAL_APIS = ['http://127.0.0.1:8000', 'http://localhost:8000']

export const localApi = (hostname) => (hostname === 'localhost' ? LOCAL_APIS[1] : LOCAL_APIS[0])
