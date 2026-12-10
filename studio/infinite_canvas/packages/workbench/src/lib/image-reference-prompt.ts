import type { ReferenceImage } from "@workbench/types/image";

export function imageReferenceLabel(index: number) {
    return `Ảnh ${index + 1}`;
}

export function buildImageReferencePromptText(prompt: string, references: ReferenceImage[]) {
    if (!references.length) return prompt;
    const labels = references.map((_, index) => imageReferenceLabel(index));
    return `Số thứ tự ảnh tham chiếu: ${labels.join(", ")}. Hãy hiểu các tham chiếu ảnh trong prompt theo các số thứ tự này.\n\n${prompt}`;
}
