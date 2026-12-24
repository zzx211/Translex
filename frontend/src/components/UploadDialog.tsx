import * as React from "react";
import { FileText, Upload, X } from "lucide-react";
import { useApp } from "../context/AppContext";
import { formatBytes } from "../lib/format";
import { Button } from "./ui/button";
import { Dialog, DialogBody, DialogContent, DialogFooter, DialogHeader } from "./ui/dialog";
import { Select } from "./ui/input";

export function UploadDialog({
  open,
  onClose,
  initialFolderId,
}: {
  open: boolean;
  onClose: () => void;
  initialFolderId: string | null;
}) {
  const { summary, enqueueFiles } = useApp();
  const [folderId, setFolderId] = React.useState<string>("");
  const [files, setFiles] = React.useState<File[]>([]);
  const inputRef = React.useRef<HTMLInputElement>(null);

  React.useEffect(() => {
    if (open) {
      setFolderId(initialFolderId || "");
      setFiles([]);
    }
  }, [open, initialFolderId]);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    const next = Array.from(list);
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}-${f.size}-${f.lastModified}`));
      return [...prev, ...next.filter((f) => !seen.has(`${f.name}-${f.size}-${f.lastModified}`))];
    });
  };

  const start = () => {
    if (!files.length) return;
    enqueueFiles(files, folderId || null);
    setFiles([]);
    onClose();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent onClose={onClose}>
        <DialogHeader
          title="上传英文文献 PDF"
          description="上传后会自动检查完整性、解析段落与句子，并交给本地模型逐页翻译。"
        />
        <DialogBody className="space-y-4">
          <div>
            <label className="block text-xs font-medium text-secondary mb-1.5">所属虚拟文件夹</label>
            <Select
              value={folderId}
              onChange={(e) => setFolderId(e.target.value)}
              className="w-full"
              aria-label="上传目标文件夹"
            >
              <option value="">未分类文献</option>
              {(summary?.folders || []).map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
            </Select>
            <p className="mt-1.5 text-[11px] text-muted">虚拟文件夹仅用于应用内分类，不会改动你的 Mac 系统目录。</p>
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              e.stopPropagation();
            }}
            onDrop={(e) => {
              e.preventDefault();
              e.stopPropagation();
              addFiles(e.dataTransfer.files);
            }}
            onClick={() => inputRef.current?.click()}
            className="rounded-[10px] border-2 border-dashed border-border-strong hover:border-accent hover:bg-surface-subtle transition-colors p-8 text-center cursor-pointer"
          >
            <Upload className="h-7 w-7 text-secondary mx-auto mb-2" />
            <div className="text-base font-semibold text-ink">点击选择 PDF，或将文件拖到这里</div>
            <div className="mt-1 text-xs text-muted">支持一次选择多个英文 PDF；扫描版 PDF 会明确提示暂不支持 OCR</div>
            <input
              ref={inputRef}
              type="file"
              accept=".pdf,application/pdf"
              multiple
              className="hidden"
              aria-label="选择 PDF 文件"
              onChange={(e) => {
                addFiles(e.target.files);
                e.target.value = "";
              }}
            />
          </div>

          {files.length > 0 && (
            <div className="space-y-1.5 max-h-48 overflow-y-auto">
              {files.map((f, idx) => {
                const isPdf = f.name.toLowerCase().endsWith(".pdf") || f.type === "application/pdf";
                return (
                  <div
                    key={`${f.name}-${f.size}-${idx}`}
                    className="flex items-center gap-2.5 rounded-[7px] border border-border bg-surface-subtle px-3 py-2 text-xs"
                  >
                    <FileText className="h-4 w-4 text-secondary shrink-0" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-ink">{f.name}</div>
                      <div className={isPdf ? "text-muted" : "text-ink font-medium"}>
                        {isPdf ? formatBytes(f.size) : "不是 PDF 文件，导入时将被忽略"}
                      </div>
                    </div>
                    <button
                      type="button"
                      aria-label={`移除 ${f.name}`}
                      onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}
                      className="text-muted hover:text-ink p-1"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button variant="default" disabled={!files.length} onClick={start}>
            开始导入{files.length ? `（${files.length}）` : ""}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
