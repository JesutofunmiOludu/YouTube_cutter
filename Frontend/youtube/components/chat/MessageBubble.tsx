import React from 'react';
import { Avatar } from '@/components/ui/Avatar';
import { FormattedText } from '@/components/ui';
import { cn } from '@/utils/cn';
import type { ChatMessage, User } from '@/types';

export interface MessageBubbleProps {
  message: ChatMessage;
  user?: User | null;
  compact?: boolean;
  onSeek?: (seconds: number) => void;
}

export const MessageBubble: React.FC<MessageBubbleProps> = ({
  message,
  user,
  compact = false,
  onSeek,
}) => {
  const isUser = message.role === 'user';
  // Fallback to current time if created_at is missing
  const createdAt = (message as any).created_at || (message as any).createdAt || new Date().toISOString();

  return (
    <div
      className={cn(
        'flex w-full',
        compact ? 'mb-0' : 'mb-4 sm:mb-6',
        isUser ? 'justify-end' : 'justify-start',
      )}
    >
      <div
        className={cn(
          'flex min-w-0',
          compact
            ? (isUser ? 'max-w-[88%] flex-row-reverse' : 'max-w-[96%] flex-row')
            : cn('max-w-[90%] sm:max-w-[80%]', isUser ? 'flex-row-reverse' : 'flex-row'),
        )}
      >
        {!compact && (
          <div className={`shrink-0 ${isUser ? 'ml-2.5 sm:ml-4' : 'mr-2.5 sm:mr-4'}`}>
            <Avatar 
              src={isUser ? user?.avatar_url : '/bot-avatar.png'}
            />
          </div>
        )}
        
        <div className={`flex flex-col min-w-0 ${isUser ? 'items-end' : 'items-start'}`}>
          <div 
            className={cn(
              compact ? 'px-3.5 py-2.5 max-w-full break-words' : 'px-3.5 sm:px-4 py-2.5 sm:py-3 max-w-full break-words',
              isUser 
                ? 'bg-primary-600 text-[color:var(--color-text-inverse)] rounded-2xl rounded-tr-sm shadow-sm' 
                : 'bg-[var(--color-bg-secondary)] border border-[color:var(--color-border-secondary)] text-[color:var(--color-text-primary)] rounded-2xl rounded-tl-sm shadow-sm',
            )}
          >
            <FormattedText content={message.content} onSeek={onSeek} className={isUser ? 'text-white [&_*]:text-white' : ''} />
          </div>
          <span className="text-caption text-[color:var(--color-text-tertiary)] mt-1 mx-1 font-mono">
           {new Date(createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
          </span>
        </div>
      </div>
    </div>
  );
};

export const TypingIndicator: React.FC<{ compact?: boolean }> = ({ compact = false }) => (
  <div className={cn('flex w-full justify-start', compact ? 'mb-0' : 'mb-4 sm:mb-6')}>
    <div className={cn('flex min-w-0 flex-row', compact ? 'max-w-[96%]' : 'max-w-[90%] sm:max-w-[80%]')}>
      {!compact && (
        <div className="shrink-0 mr-2.5 sm:mr-4">
          <Avatar src="/bot-avatar.png" />
        </div>
      )}
      <div className="flex flex-col items-start justify-center">
        <div className="px-4 py-3 bg-[var(--color-bg-secondary)] border border-[color:var(--color-border-secondary)] rounded-2xl rounded-tl-sm h-10 flex items-center gap-1">
          <div className="w-1.5 h-1.5 rounded-full bg-primary-400 animate-pulse" />
          <div className="w-1.5 h-1.5 rounded-full bg-primary-400 animate-pulse" style={{ animationDelay: '150ms' }} />
          <div className="w-1.5 h-1.5 rounded-full bg-primary-400 animate-pulse" style={{ animationDelay: '300ms' }} />
        </div>
      </div>
    </div>
  </div>
);
