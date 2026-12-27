import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "./components/toast.jsx";

async function request(path, options) {
  const res = await fetch(`/api${path}`, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `${res.status} ${res.statusText}`);
  return body;
}

export const useApi = (path, options = {}) => useQuery({ queryKey: [path], queryFn: () => request(path), ...options });

export const fileUrl = (path) => `/api/file?path=${encodeURIComponent(path)}`;

/** POST helper: mutate(path) or mutate({ path, body }). Shows a toast with the server's message. */
export function useAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (arg) => {
      const { path, body } = typeof arg === "string" ? { path: arg } : arg;
      const form = body instanceof FormData; // file uploads go as multipart
      return request(path, {
        method: "POST",
        headers: body && !form ? { "Content-Type": "application/json" } : undefined,
        body: form ? body : body ? JSON.stringify(body) : undefined,
      });
    },
    onSuccess: (data) => {
      if (data?.message) toast(data.message, "success");
      qc.invalidateQueries();
    },
    onError: (err) => toast(err.message, "error"),
  });
}
