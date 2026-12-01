import mitt, { type Emitter } from "mitt";

type Events = {
    sessionCreated: void;
    sessionDeleted: string;
    sessionUpdated: string;
    articleDeleted: void;
    uploadProgress: {
      uploadId: string;
      type: "progress" | "complete" | "error";
      stage?: string;
      progress?: number;
      message?: string;
    };
};

export const eventBus: Emitter<Events> = mitt<Events>();
