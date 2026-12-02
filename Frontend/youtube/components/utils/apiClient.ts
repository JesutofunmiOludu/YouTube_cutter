import axios from 'axios'
import { useAuthStore } from '@/store/auth.store'
import type { UserVideo } from '@/types'
import { isPublicAuthRequest } from '../../utils/authErrors'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

export const apiClient = axios.create({
  baseURL: `${API_URL}/api`,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Request interceptor to attach JWT token
apiClient.interceptors.request.use(
  (config) => {
    const token = useAuthStore.getState().token
    if (token && !isPublicAuthRequest(config.url)) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => Promise.reject(error)
)

// Response interceptor to handle token refresh automatically
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config
    if (
      error.response?.status === 401 &&
      originalRequest &&
      !originalRequest._retry &&
      !isPublicAuthRequest(originalRequest.url)
    ) {
      originalRequest._retry = true
      try {
        const refreshToken = useAuthStore.getState().refreshToken
        if (refreshToken) {
          const res = await axios.post(`${API_URL}/api/auth/refresh/`, { refresh: refreshToken })
          const access = res.data.access
          
          const user = useAuthStore.getState().user
          if (user) {
            useAuthStore.getState().setAuth(user, access)
          }
          
          if (originalRequest.headers) {
            originalRequest.headers.Authorization = `Bearer ${access}`
          }
          return apiClient(originalRequest)
        }
      } catch (refreshError) {
        // Refresh token failed/expired — log user out
        useAuthStore.getState().clearAuth()
        if (typeof window !== 'undefined') {
          window.location.href = '/login'
        }
      }
    }

    if (error.response?.status === 429) {
      const headers = error.response.headers || {}
      const retryAfter = headers['retry-after'] || headers['Retry-After']
      const serverMsg = error.response?.data?.error?.message || error.response?.data?.detail
      const message =
        serverMsg && !String(serverMsg).toLowerCase().includes('request was throttled')
          ? serverMsg
          : retryAfter
            ? `You're making requests too fast. Please wait ${retryAfter} seconds before trying again.`
            : `You've reached the request rate limit. Please wait a moment before trying again.`

      if (typeof window !== 'undefined') {
        window.dispatchEvent(
          new CustomEvent('app:toast', {
            detail: { type: 'warning', message, duration: 6000 },
          })
        )
      }
    }

    return Promise.reject(error)
  }
)

/** Extract human-readable error message from DRF / custom_exception_handler payloads. */
export function getApiErrorMessage(err: any, fallback = 'An unexpected error occurred.'): string {
  const errPayload = err?.response?.data?.error
  if (typeof errPayload === 'string' && errPayload) return errPayload
  const detailMsg = errPayload?.details?.[0]?.message
  if (detailMsg) return String(detailMsg)
  if (errPayload?.message && errPayload.message !== 'Request validation failed.') {
    return String(errPayload.message)
  }
  return String(
    errPayload?.message ||
    err?.response?.data?.detail ||
    err?.message ||
    fallback
  )
}

/** Persist a transient (`uv_...`) search/URL video candidate into a real UserVideo UUID. */
export async function ensureUserVideoRecord(video: UserVideo): Promise<string> {
  if (!video.id.startsWith('uv_')) {
    return video.id
  }
  const ytId = video.video.youtube_id
  const payload: Record<string, unknown> = {
    youtube_id: ytId,
    storage_type: 'reference',
  }
  if (video.video.title && video.video.title !== `YouTube Video (${ytId})`) {
    payload.title = video.video.title
  }
  if (video.video.channel_name && video.video.channel_name !== 'YouTube') {
    payload.channel_name = video.video.channel_name
  }
  if (typeof video.video.duration_seconds === 'number' && video.video.duration_seconds > 0) {
    payload.duration_seconds = video.video.duration_seconds
  }
  if (video.video.thumbnail_url) {
    payload.thumbnail_url = video.video.thumbnail_url
  }
  const videoRes = await apiClient.post('/videos/', payload)
  return videoRes.data.id
}
