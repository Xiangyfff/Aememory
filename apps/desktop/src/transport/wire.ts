/**
 * 线路协议：WebSocket 子协议名、二进制头与各类帧的上限。
 *
 * 两边各留一份常量，改这里必须同步 engine/src/companion_engine/protocol.py。
 * 二进制头固定 21 字节：1 字节类型 + 16 字节 turn_id + 4 字节序号（大端）。
 */
export const protocolName = "companion.v1";
export const authPrefix = "bearer.";
export const headerBytes = 21;

/** 客户端 → 引擎 */
export const kindPcm = 1;
export const kindImage = 2;
/** 引擎 → 客户端 */
export const kindSpeech = 3;
export const kindSpeechPcm = 4;

export const frameBytes = 640;
export const maxFrames = 1500;
export const speechChunkBytes = 32 * 1024;
export const maxSpeechBytes = 8 * 1024 * 1024;
