import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

async function request(path, options) {
  const res = await fetch(`/api${path}`, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `${res.status} ${res.statusText}`);
  return body;
}

export const useApi = (path, options = {}) => useQuery({ queryKey: [path], queryFn: () => request(path), ...options });

export const fileUrl = (path) => `/api/file?path=${encodeURIComponent(path)}`;

export function useAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (path) => request(path, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries(),
  });
}
