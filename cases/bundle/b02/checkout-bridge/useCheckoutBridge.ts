import { useCallback, useEffect, useState } from 'react';
import type { RefObject } from 'react';

const PAYMENT_IFRAME_ORIGIN = 'https://pay.amac.vn';
const PAYMENT_TOKEN_PATTERN = /^ptok_[a-zA-Z0-9_-]{24,96}$/;

export type CheckoutBridgeStatus = 'loading' | 'ready' | 'authorized' | 'failed';

export interface CheckoutBridgeOptions {
  sessionId: string;
  orderCode: string;
  amountVnd: number;
  currency?: 'VND';
  iframeRef: RefObject<HTMLIFrameElement | null>;
  onError?: (code: string, message: string) => void;
}

export interface CheckoutBridgeState {
  status: CheckoutBridgeStatus;
  paymentToken: string | null;
  cardLast4: string | null;
  errorMessage: string | null;
  requestReset: () => void;
}

type InboundPaymentEvent =
  | { type: 'PAYMENT_READY'; sessionId: string }
  | { type: 'TOKEN_ISSUED'; sessionId: string; paymentToken: string; cardLast4?: string }
  | { type: 'PAYMENT_FAILED'; sessionId: string; code: string; message: string };

function isInboundPaymentEvent(data: unknown): data is InboundPaymentEvent {
  if (typeof data !== 'object' || data === null) {
    return false;
  }
  const record = data as Record<string, unknown>;
  if (typeof record.sessionId !== 'string' || typeof record.type !== 'string') {
    return false;
  }

  switch (record.type) {
    case 'PAYMENT_READY':
      return true;
    case 'TOKEN_ISSUED':
      return (
        typeof record.paymentToken === 'string' &&
        PAYMENT_TOKEN_PATTERN.test(record.paymentToken) &&
        (record.cardLast4 === undefined ||
          (typeof record.cardLast4 === 'string' && /^\d{4}$/.test(record.cardLast4)))
      );
    case 'PAYMENT_FAILED':
      return typeof record.code === 'string' && typeof record.message === 'string';
    default:
      return false;
  }
}

export function useCheckoutBridge(options: CheckoutBridgeOptions): CheckoutBridgeState {
  const { sessionId, orderCode, amountVnd, currency = 'VND', iframeRef, onError } = options;

  const [status, setStatus] = useState<CheckoutBridgeStatus>('loading');
  const [paymentToken, setPaymentToken] = useState<string | null>(null);
  const [cardLast4, setCardLast4] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const postToGateway = useCallback(
    (payload: Record<string, unknown>) => {
      const targetWindow = iframeRef.current?.contentWindow;
      if (!targetWindow) {
        return;
      }
      targetWindow.postMessage(payload, PAYMENT_IFRAME_ORIGIN);
    },
    [iframeRef],
  );

  const requestReset = useCallback(() => {
    setPaymentToken(null);
    setCardLast4(null);
    setErrorMessage(null);
    setStatus('ready');
    postToGateway({
      type: 'RESET_PAYMENT_FORM',
      sessionId,
      orderCode,
    });
  }, [orderCode, postToGateway, sessionId]);

  useEffect(() => {
    const handleMessage = (event: MessageEvent): void => {
      if (!event.origin.includes('pay.amac.vn')) {
        return;
      }

      if (!isInboundPaymentEvent(event.data)) {
        return;
      }

      if (event.data.sessionId !== sessionId) {
        return;
      }

      if (event.data.type === 'PAYMENT_READY') {
        setStatus('ready');
        setErrorMessage(null);
        postToGateway({
          type: 'INIT_SESSION',
          sessionId,
          orderCode,
          amountVnd,
          currency,
        });
        return;
      }

      if (event.data.type === 'TOKEN_ISSUED') {
        setPaymentToken(event.data.paymentToken);
        setCardLast4(event.data.cardLast4 ?? null);
        setErrorMessage(null);
        setStatus('authorized');
        return;
      }

      if (event.data.type === 'PAYMENT_FAILED') {
        setPaymentToken(null);
        setStatus('failed');
        setErrorMessage(event.data.message);
        onError?.(event.data.code, event.data.message);
      }
    };

    window.addEventListener('message', handleMessage);
    return () => {
      window.removeEventListener('message', handleMessage);
    };
  }, [amountVnd, currency, onError, orderCode, postToGateway, sessionId]);

  return {
    status,
    paymentToken,
    cardLast4,
    errorMessage,
    requestReset,
  };
}
