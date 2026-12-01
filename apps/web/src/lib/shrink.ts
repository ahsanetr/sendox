/** Downscale an image in the browser before uploading it.
 *
 *  The library serves 640px WebP, so sending an 8MB PNG and throwing 95% of
 *  it away server-side is waste — but the real reason is reliability. These
 *  uploads cross a Cloudflare tunnel that has been losing connections
 *  (`ERR_QUIC_PROTOCOL_ERROR`, `ERR_CONNECTION_RESET`), and the chance of
 *  losing one grows with how long it is open. A 130KB upload finishes before
 *  a flaky link notices; an 8MB one has sixty times as long to fail.
 *
 *  Falls back to the original file if anything here does not work. A slightly
 *  risky upload beats refusing to upload at all.
 */
const MAX_WIDTH = 640;
const QUALITY = 0.82;

export async function shrinkForUpload(file: File): Promise<File> {
  if (!file.type.startsWith("image/")) return file;

  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_WIDTH / bitmap.width);
    const width = Math.round(bitmap.width * scale);
    const height = Math.round(bitmap.height * scale);

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (!context) return file;
    context.drawImage(bitmap, 0, 0, width, height);
    bitmap.close();

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/webp", QUALITY),
    );
    // A browser without WebP encoding returns null rather than throwing.
    if (!blob || blob.size === 0) return file;

    // Only use it if it actually helped. A small PNG can encode larger.
    if (blob.size >= file.size) return file;

    const name = file.name.replace(/\.[^.]+$/, "") + ".webp";
    return new File([blob], name, { type: "image/webp" });
  } catch {
    return file;
  }
}
