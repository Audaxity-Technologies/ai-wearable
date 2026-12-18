import type { CaptureReceipt } from './nativeCapture';

/** Never relinquish native ownership before the durable queue commits. */
export async function importCaptureReceipts(
  receipts: CaptureReceipt[],
  enqueue: (receipt: CaptureReceipt) => Promise<void>,
  acknowledge: (id: string) => void,
): Promise<void> {
  for (const receipt of receipts) {
    await enqueue(receipt);
    acknowledge(receipt.id);
  }
}
