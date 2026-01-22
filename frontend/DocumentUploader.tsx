import React, { useRef, useState, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { UploadCloud, FileText, CheckCircle2, XCircle } from "lucide-react";
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

// Utility for class merging
function cn(...inputs: ClassValue[]) {
    return twMerge(clsx(inputs));
}

interface FileStatus {
    id: string;
    file: File;
    progress: number;
    status: "queued" | "uploading" | "complete" | "error";
    error?: string;
}

interface DocumentUploaderProps {
    /** API endpoint to initiate upload (returns signed URL) */
    initiateUploadUrl: string;
    /** API endpoint to confirm upload (triggers processing) */
    confirmUploadUrl: (documentId: string) => string;
    /** Header getter for auth */
    getHeaders?: () => Promise<Record<string, string>>;
    onUploadComplete?: () => void;
    /** Optional custom trigger element */
    trigger?: React.ReactNode;
}

/**
 * Magnetic Dropzone File Uploader
 *
 * Features:
 * - Drag physics
 * - Optimistic UI
 * - Progress tracking
 */
export function DocumentUploader({
    initiateUploadUrl,
    confirmUploadUrl,
    getHeaders,
    onUploadComplete,
    trigger
}: DocumentUploaderProps) {
    const [dragActive, setDragActive] = useState(false);
    const [files, setFiles] = useState<FileStatus[]>([]);
    const inputRef = useRef<HTMLInputElement>(null);

    const uploadSingleFile = useCallback(async (fileItem: FileStatus) => {
        setFiles(prev => prev.map(f =>
            f.id === fileItem.id ? { ...f, status: "uploading", progress: 0 } : f
        ));

        try {
            const headers = getHeaders ? await getHeaders() : {};

            // 1. Initiate
            const initRes = await fetch(initiateUploadUrl, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', ...headers },
                body: JSON.stringify({
                    filename: fileItem.file.name,
                    content_type: fileItem.file.type
                })
            });

            if (!initRes.ok) throw new Error("Failed to initiate upload");

            const { document_id, upload_url } = await initRes.json();

            setFiles(prev => prev.map(f =>
                f.id === fileItem.id ? { ...f, progress: 15 } : f
            ));

            // 2. Upload to Storage (PUT) using XMLHttpRequest for progress
            await new Promise<void>((resolve, reject) => {
                const xhr = new XMLHttpRequest();
                xhr.open('PUT', upload_url);
                xhr.setRequestHeader('Content-Type', fileItem.file.type);

                xhr.upload.onprogress = (event) => {
                    if (event.lengthComputable) {
                        // Map 0-100% of upload to 15-90% of total progress
                        const uploadPercent = (event.loaded / event.total);
                        const totalProgress = 15 + Math.round(uploadPercent * 75);
                        setFiles(prev => prev.map(f =>
                            f.id === fileItem.id ? { ...f, progress: totalProgress } : f
                        ));
                    }
                };

                xhr.onload = () => {
                    if (xhr.status >= 200 && xhr.status < 300) {
                        resolve();
                    } else {
                        reject(new Error(`Upload failed with status ${xhr.status}`));
                    }
                };

                xhr.onerror = () => reject(new Error("Network error during upload"));
                xhr.send(fileItem.file);
            });

            setFiles(prev => prev.map(f =>
                f.id === fileItem.id ? { ...f, progress: 95 } : f
            ));

            // 3. Confirm
            const confirmRes = await fetch(confirmUploadUrl(document_id), {
                method: 'POST',
                headers: { ...headers }
            });

            if (!confirmRes.ok) throw new Error("Failed to confirm upload");

            setFiles(prev => prev.map(f =>
                f.id === fileItem.id ? { ...f, status: "complete", progress: 100 } : f
            ));

            if (onUploadComplete) {
                onUploadComplete();
            }

        } catch (error) {
            console.error(`Failed to upload ${fileItem.file.name}:`, error);
            setFiles(prev => prev.map(f =>
                f.id === fileItem.id ? { ...f, status: "error", error: "Upload failed" } : f
            ));
        }
    }, [initiateUploadUrl, confirmUploadUrl, getHeaders, onUploadComplete]);

    const handleFiles = useCallback((newFiles: File[]) => {
        if (!newFiles.length) return;

        const fileItems: FileStatus[] = newFiles.map(f => ({
            id: crypto.randomUUID(),
            file: f,
            progress: 0,
            status: "queued"
        }));

        setFiles(prev => [...prev, ...fileItems]);
        fileItems.forEach(item => uploadSingleFile(item));
    }, [uploadSingleFile]);

    // Drag handlers
    const handleDrag = useCallback((e: React.DragEvent, active: boolean) => {
        e.preventDefault(); e.stopPropagation();
        setDragActive(active);
    }, []);

    const handleDrop = useCallback((e: React.DragEvent) => {
        e.preventDefault(); e.stopPropagation();
        setDragActive(false);
        if (e.dataTransfer.files?.length) {
            handleFiles(Array.from(e.dataTransfer.files));
        }
    }, [handleFiles]);

    return (
        <div className="w-full space-y-4 font-sans">
            {trigger ? (
                <div onClick={() => inputRef.current?.click()} className="cursor-pointer">
                    <input
                        ref={inputRef}
                        type="file"
                        multiple
                        className="hidden"
                        onChange={(e) => e.target.files && handleFiles(Array.from(e.target.files))}
                    />
                    {trigger}
                </div>
            ) : (
                <motion.div
                    role="button"
                    tabIndex={0}
                    layout
                    className={cn(
                        "relative group cursor-pointer overflow-hidden rounded-2xl border-2 border-dashed p-8 transition-colors duration-300 ease-out focus:outline-none",
                        dragActive
                            ? "border-blue-500 bg-blue-50/50 scale-[1.02]"
                            : "border-gray-200 hover:border-blue-400 hover:bg-gray-50"
                    )}
                    onDragEnter={(e: React.DragEvent) => handleDrag(e, true)}
                    onDragLeave={(e: React.DragEvent) => handleDrag(e, false)}
                    onDragOver={(e: React.DragEvent) => e.preventDefault()}
                    onDrop={handleDrop}
                    onClick={() => inputRef.current?.click()}
                    whileTap={{ scale: 0.98 }}
                >
                    <input
                        ref={inputRef}
                        type="file"
                        multiple
                        className="hidden"
                        onChange={(e) => e.target.files && handleFiles(Array.from(e.target.files))}
                    />

                    <div className="flex flex-col items-center justify-center space-y-4 text-center">
                        <motion.div
                            animate={dragActive ? { y: -8, scale: 1.1 } : { y: 0, scale: 1 }}
                            className="rounded-full bg-white p-4 shadow-lg ring-1 ring-gray-100"
                        >
                            <UploadCloud
                                className={cn(
                                    "h-8 w-8 transition-colors",
                                    dragActive ? "text-blue-500" : "text-gray-400"
                                )}
                            />
                        </motion.div>

                        <div className="space-y-1">
                            <p className="text-lg font-medium tracking-tight text-gray-900">
                                Upload Documents
                            </p>
                            <p className="text-sm text-gray-500">
                                PDF, DOCX, XLSX, TXT, EML, IMAGES
                            </p>
                        </div>
                    </div>
                </motion.div>
            )}

            {/* File List */}
            <div className="space-y-2">
                <AnimatePresence mode="popLayout">
                    {files.map((item) => (
                        <motion.div
                            key={item.id}
                            initial={{ opacity: 0, y: 20 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, scale: 0.9 }}
                            layout
                            className={cn(
                                "relative overflow-hidden rounded-xl border bg-white p-3 shadow-sm",
                                item.status === "error" ? "border-red-200" : "border-gray-100"
                            )}
                        >
                            <div className="flex items-center justify-between gap-3">
                                <div className="flex items-center gap-3">
                                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gray-50">
                                        <FileText className="h-4 w-4 text-blue-500" />
                                    </div>
                                    <div className="min-w-0">
                                        <p className="truncate text-sm font-medium text-gray-700">
                                            {item.file.name}
                                        </p>
                                        <div className="flex items-center gap-2">
                                            <div className="h-1 w-24 rounded-full bg-gray-100 overflow-hidden">
                                                <div
                                                    className="h-full bg-blue-500 transition-all duration-300"
                                                    style={{ width: `${item.progress}%` }}
                                                />
                                            </div>
                                            <span className="text-xs text-gray-400">{item.progress}%</span>
                                        </div>
                                    </div>
                                </div>
                                {item.status === 'complete' && <CheckCircle2 className="h-5 w-5 text-green-500" />}
                                {item.status === 'error' && <XCircle className="h-5 w-5 text-red-500" />}
                            </div>
                        </motion.div>
                    ))}
                </AnimatePresence>
            </div>
        </div>
    );
}
