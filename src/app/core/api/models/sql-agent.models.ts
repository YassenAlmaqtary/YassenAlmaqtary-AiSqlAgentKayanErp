export interface SqlAgentAskResponse {
  answer: string;
  sql?: string;
  progress?: string;
  progress_history?: string[];
}