import { useCallback, useEffect, useState } from "react";
import { Button, Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";
import { api, openInBrowser, type IBroadcastState } from "./api";

/** Connecting to iBroadcast: opens its approval page, then waits for it. */
export function useConnect(setIb: (state: IBroadcastState) => void, onConnected: () => void, fail: (e: unknown) => void) {
  const [open, setOpen] = useState(false);

  const connect = useCallback(async () => {
    setOpen(true);
    try {
      const state = await api.connect();
      setIb(state);
      if (state.url) await openInBrowser(state.url);
    } catch (e) { fail(e); }
  }, [setIb, fail]);

  useEffect(() => {
    if (!open) return;
    const timer = setInterval(async () => {
      try {
        const state = await api.ibroadcast();
        setIb(state);
        if (state.account === "connected" && !state.connecting) {
          setOpen(false);
          onConnected();
        }
      } catch (e) { fail(e); }
    }, 2000);
    return () => clearInterval(timer);
  }, [open, setIb, onConnected, fail]);

  return { connect, open, setOpen };
}

export function ConnectSheet({ open, ib, onOpenChange, onRetry }: {
  open: boolean; ib: IBroadcastState | null; onOpenChange: (open: boolean) => void; onRetry: () => void;
}) {
  const failed = !!ib?.message && !ib.connecting;
  return (
    <ModalOverlay isOpen={open} onOpenChange={onOpenChange} isDismissable className="overlay">
      <Modal className="sheet alert">
        <Dialog className="sheet-dialog" aria-label="Connect iBroadcast">
          {({ close }) => (
            <>
              <Heading slot="title">Approve Magpie in iBroadcast</Heading>
              {failed ? <p>{ib!.message}</p> : (
                <>
                  {ib?.code && <p>Code: <b className="code-text">{ib.code}</b></p>}
                  <p className="muted"><span className="spin" aria-hidden /> Waiting…</p>
                </>
              )}
              <div className="sheet-buttons">
                <Button className="btn" onPress={close}>Cancel</Button>
                {failed
                  ? <Button className="btn primary" onPress={onRetry}>Try Again</Button>
                  : <Button className="btn primary" isDisabled={!ib?.url} onPress={() => ib?.url && openInBrowser(ib.url)}>Open Page</Button>}
              </div>
            </>
          )}
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}
