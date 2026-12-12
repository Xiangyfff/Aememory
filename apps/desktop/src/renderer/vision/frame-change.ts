type Pixels = Pick<ImageData, "width" | "height" | "data">;

export type FrameChange = "initial" | "unchanged" | "pending" | "changed";

const gridColumns = 16;
const gridRows = 9;
const channelDifference = 20;

function summarize({ width, height, data }: Pixels) {
  const columns = Math.min(gridColumns, width);
  const rows = Math.min(gridRows, height);
  const colors = new Uint8Array(columns * rows * 3);
  let index = 0;
  for (let row = 0; row < rows; row++) {
    const top = Math.floor(row * height / rows);
    const bottom = Math.floor((row + 1) * height / rows);
    for (let column = 0; column < columns; column++) {
      const left = Math.floor(column * width / columns);
      const right = Math.floor((column + 1) * width / columns);
      let red = 0, green = 0, blue = 0;
      for (let y = top; y < bottom; y++) {
        for (let x = left; x < right; x++) {
          const offset = (y * width + x) * 4;
          red += data[offset];
          green += data[offset + 1];
          blue += data[offset + 2];
        }
      }
      const pixels = (right - left) * (bottom - top);
      colors[index++] = Math.round(red / pixels);
      colors[index++] = Math.round(green / pixels);
      colors[index++] = Math.round(blue / pixels);
    }
  }
  return { width, height, colors };
}

function changedFraction(left: Uint8Array, right: Uint8Array) {
  let changed = 0;
  for (let i = 0; i < left.length; i += 3) {
    if (Math.max(Math.abs(left[i] - right[i]), Math.abs(left[i + 1] - right[i + 1]),
                 Math.abs(left[i + 2] - right[i + 2])) >= channelDifference) changed++;
  }
  return changed / (left.length / 3);
}

export class FrameChangeDetector {
  private reference?: ReturnType<typeof summarize>;
  private candidate?: Uint8Array;

  constructor(private readonly changeCoverage = 0.15, private readonly stableCoverage = 0.08) {}

  reset() {
    this.reference = undefined;
    this.candidate = undefined;
  }

  accept(frame: Pixels): FrameChange {
    const current = summarize(frame);
    const reference = this.reference;
    if (!reference || reference.width !== frame.width || reference.height !== frame.height) {
      this.reference = current;
      this.candidate = undefined;
      return "initial";
    }
    if (changedFraction(reference.colors, current.colors) < this.changeCoverage) {
      this.candidate = undefined;
      return "unchanged";
    }
    if (this.candidate && changedFraction(this.candidate, current.colors) <= this.stableCoverage) {
      this.reference = current;
      this.candidate = undefined;
      return "changed";
    }
    this.candidate = current.colors;
    return "pending";
  }
}
