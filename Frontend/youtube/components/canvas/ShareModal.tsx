// ============================================================
// VidMind AI — ShareModal Component
// components/canvas/ShareModal.tsx
//
// Manage public canvas sharing, secret tokens, and link copying.
// ============================================================

import React, { useState, useEffect, useCallback } from 'react'
import {
  X,
  Share2,
  Copy,
  Check,
  ExternalLink,
  Globe,
  Lock,
  RotateCw,
  Sparkles,
} from 'lucide-react'
import { cn } from '@/utils/cn'
import { apiClient } from '@/utils/apiClient'
import { useToast } from '@/components/ui/Toast'

export interface ShareModalProps {
  isOpen: boolean
  onClose: () => void
  userVideoId: string
  activeFormat: string
  videoTitle?: string
  initialIsPublic?: boolean
  initialShareToken?: string
  onShareStateChange?: (isPublic: boolean, shareToken: string) => void
}

export const ShareModal: React.FC<ShareModalProps> = ({
  isOpen,
  onClose,
  userVideoId,
  activeFormat,
  videoTitle,
  initialIsPublic = false,
  initialShareToken,
  onShareStateChange,
}) => {
  const { toast } = useToast()
  const [isPublic, setIsPublic] = useState(initialIsPublic)
  const [shareToken, setShareToken] = useState<string | null>(initialShareToken || null)
  const [isLoading, setIsLoading] = useState(false)
  const [isToggling, setIsToggling] = useState(false)
  const [isRegenerating, setIsRegenerating] = useState(false)
  const [copied, setCopied] = useState(false)

  // Fetch current share status on modal open
  useEffect(() => {
    if (!isOpen || !userVideoId) return
    setIsLoading(true)

    apiClient
      .get(`/videos/${userVideoId}/share/`)
      .then((res) => {
        setIsPublic(Boolean(res.data.is_public))
        setShareToken(res.data.share_token)
        onShareStateChange?.(Boolean(res.data.is_public), res.data.share_token)
      })
      .catch((err) => {
        console.error('Failed to load share settings', err)
      })
      .finally(() => {
        setIsLoading(false)
      })
  }, [isOpen, userVideoId, onShareStateChange])

  // Toggle public sharing
  const handleToggleShare = useCallback(async () => {
    setIsToggling(true)
    const nextPublic = !isPublic

    try {
      const res = await apiClient.post(`/videos/${userVideoId}/share/`, {
        is_public: nextPublic,
      })
      setIsPublic(Boolean(res.data.is_public))
      setShareToken(res.data.share_token)
      onShareStateChange?.(Boolean(res.data.is_public), res.data.share_token)

      if (nextPublic) {
        toast.success('Public link activated!')
      } else {
        toast.info('Canvas is now private.')
      }
    } catch (err) {
      console.error('Failed to toggle share', err)
      toast.error('Failed to update share setting.')
    } finally {
      setIsToggling(false)
    }
  }, [isPublic, userVideoId, onShareStateChange, toast])

  // Regenerate secret token (revokes previous links)
  const handleRegenerate = useCallback(async () => {
    if (!confirm('Regenerating will revoke any previously shared links. Continue?')) return
    setIsRegenerating(true)

    try {
      const res = await apiClient.post(`/videos/${userVideoId}/share/`, {
        regenerate: true,
        is_public: true,
      })
      setIsPublic(true)
      setShareToken(res.data.share_token)
      onShareStateChange?.(true, res.data.share_token)
      toast.success('Generated a new secret share link!')
    } catch (err) {
      console.error('Failed to regenerate token', err)
      toast.error('Failed to regenerate link.')
    } finally {
      setIsRegenerating(false)
    }
  }, [userVideoId, onShareStateChange, toast])

  // Escape key closes modal
  useEffect(() => {
    if (!isOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [isOpen, onClose])

  if (!isOpen) return null

  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  const shareUrl = shareToken
    ? `${origin}/share/${shareToken}?format=${activeFormat}`
    : ''

  const handleCopy = () => {
    if (!shareUrl) return
    navigator.clipboard.writeText(shareUrl)
    setCopied(true)
    toast.success('Share link copied to clipboard!')
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      {/* Backdrop */}
      <div
        onClick={onClose}
        className="absolute inset-0 bg-slate-900/40 backdrop-blur-xs animate-in fade-in duration-200"
      />

      {/* Modal Dialog */}
      <div className="relative w-full max-w-lg bg-white rounded-2xl shadow-2xl border border-slate-200 p-6 space-y-5 animate-in fade-in zoom-in-95 duration-150 z-10 text-slate-800">
        {/* Header */}
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-indigo-50 border border-indigo-200 text-indigo-600 flex items-center justify-center shrink-0">
              <Share2 className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-slate-900">
                Share Knowledge Canvas
              </h3>
              <p className="text-xs text-slate-500 truncate max-w-xs">
                {videoTitle || 'Visual knowledge breakdown'}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
            aria-label="Close"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Share Toggle Card */}
        <div className="p-4 rounded-xl border border-slate-200/90 bg-slate-50/70 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              {isPublic ? (
                <div className="w-7 h-7 rounded-lg bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0">
                  <Globe className="w-4 h-4" />
                </div>
              ) : (
                <div className="w-7 h-7 rounded-lg bg-slate-200 text-slate-600 flex items-center justify-center shrink-0">
                  <Lock className="w-4 h-4" />
                </div>
              )}
              <div>
                <span className="text-xs font-semibold text-slate-900">
                  {isPublic ? 'Public Web Link Active' : 'Private (Only you)'}
                </span>
                <p className="text-[11px] text-slate-500">
                  {isPublic
                    ? 'Anyone with this secret link can view this canvas.'
                    : 'Enable to generate a shareable read-only link.'}
                </p>
              </div>
            </div>

            {/* Toggle Switch */}
            <button
              type="button"
              onClick={handleToggleShare}
              disabled={isToggling || isLoading}
              className={cn(
                'relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-indigo-600 focus:ring-offset-2',
                isPublic ? 'bg-indigo-600' : 'bg-slate-300'
              )}
              role="switch"
              aria-checked={isPublic}
            >
              <span
                className={cn(
                  'pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-md ring-0 transition duration-200 ease-in-out',
                  isPublic ? 'translate-x-5' : 'translate-x-0'
                )}
              />
            </button>
          </div>

          {/* Copyable Link Input when public */}
          {isPublic && shareUrl && (
            <div className="space-y-2 pt-2 border-t border-slate-200">
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  readOnly
                  value={shareUrl}
                  className="w-full px-3 py-2 text-xs rounded-xl bg-white border border-slate-300 text-slate-800 font-mono select-all focus:outline-none focus:ring-1 focus:ring-indigo-500"
                />
                <button
                  type="button"
                  onClick={handleCopy}
                  className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-indigo-600 text-white hover:bg-indigo-700 active:scale-95 transition-all shrink-0 shadow-xs"
                >
                  {copied ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-300" />
                      <span>Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" />
                      <span>Copy Link</span>
                    </>
                  )}
                </button>
              </div>

              {/* Action utilities */}
              <div className="flex items-center justify-between text-[11px] text-slate-500 pt-1">
                <a
                  href={shareUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-indigo-600 hover:text-indigo-800 font-medium"
                >
                  <ExternalLink className="w-3 h-3" />
                  <span>Preview as visitor</span>
                </a>

                <button
                  type="button"
                  onClick={handleRegenerate}
                  disabled={isRegenerating}
                  className="inline-flex items-center gap-1 text-slate-500 hover:text-rose-600 transition-colors"
                >
                  <RotateCw className={cn('w-3 h-3', isRegenerating && 'animate-spin')} />
                  <span>Reset link</span>
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Feature info banner */}
        <div className="flex items-start gap-2.5 p-3 rounded-xl bg-amber-50/70 border border-amber-200/70 text-amber-900 text-[11px] leading-relaxed">
          <Sparkles className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
          <div>
            <span className="font-semibold">Interactive Read-Only View:</span> Visitors can pan, zoom, click concepts to explore details, switch between all 5 diagram formats, and export to PNG or Markdown without an account.
          </div>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 rounded-xl text-xs font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700 transition-colors"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  )
}

export default ShareModal
