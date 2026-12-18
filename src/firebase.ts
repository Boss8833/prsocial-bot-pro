import { initializeApp } from "firebase/app";
import {
  getAuth,
  getRedirectResult,
  GoogleAuthProvider,
  signInWithPopup,
  signInWithRedirect,
  signOut,
  type User,
} from "firebase/auth";
import {
  getFirestore,
  doc,
  getDocFromServer,
} from "firebase/firestore";
import firebaseConfig from "../firebase-applet-config.json";

const app = initializeApp(firebaseConfig);
export const db = getFirestore(app, firebaseConfig.firestoreDatabaseId);
export const auth = getAuth(app);

const googleProvider = new GoogleAuthProvider();
googleProvider.setCustomParameters({ prompt: "select_account" });

export function formatAuthError(error: unknown): string {
  const code = String((error as { code?: string } | null)?.code || "");
  const host = typeof window !== "undefined" ? window.location.hostname : "";
  if (code === "auth/unauthorized-domain") {
    return `الدومين (${host}) غير مضاف في النطاقات المصرح بها (Authorized domains) داخل إعدادات Firebase Authentication لمشروع ${firebaseConfig.projectId}`;
  }
  if (code === "auth/popup-blocked") {
    return "المتصفح منع النافذة المنبثقة — اسمح بالنوافذ المنبثقة أو أعد المحاولة للتحويل التلقائي";
  }
  if (code === "auth/popup-closed-by-user" || code === "auth/cancelled-popup-request") {
    return "تم إغلاق نافذة تسجيل دخول Google قبل إتمام العملية";
  }
  if (code === "auth/network-request-failed") {
    return "تعذر الاتصال بخدمة Google — تحقق من الشبكة ثم أعد المحاولة";
  }
  const msg = error instanceof Error ? error.message : String(error || "");
  return msg ? `تعذر تسجيل الدخول عبر Google (${code || msg.slice(0, 80)})` : "تعذر تسجيل الدخول السحابي عبر Google";
}

export async function resolveRedirectSignIn(): Promise<User | null> {
  const res = await getRedirectResult(auth);
  return res?.user ?? null;
}

export async function signInWithGoogle(): Promise<User | "redirect"> {
  const inIframe = typeof window !== "undefined" && window.self !== window.top;
  try {
    const cred = await signInWithPopup(auth, googleProvider);
    return cred.user;
  } catch (err) {
    const code = String((err as { code?: string } | null)?.code || "");
    const shouldRedirect =
      !inIframe &&
      (code === "auth/popup-blocked" ||
        code === "auth/operation-not-supported-in-this-environment" ||
        code === "auth/web-storage-unsupported");
    if (shouldRedirect) {
      await signInWithRedirect(auth, googleProvider);
      return "redirect";
    }
    throw err;
  }
}

export async function signOutUser(): Promise<void> {
  await signOut(auth);
}

async function testConnection(): Promise<void> {
  try {
    await getDocFromServer(doc(db, "test", "connection"));
  } catch (error) {
    if (error instanceof Error && error.message.includes("the client is offline")) {
      console.error("Please check your Firebase configuration.");
    }
  }
}
void testConnection();

export enum OperationType {
  CREATE = "create",
  UPDATE = "update",
  DELETE = "delete",
  LIST = "list",
  GET = "get",
  WRITE = "write",
}

export interface FirestoreErrorInfo {
  error: string;
  operationType: OperationType;
  path: string | null;
  authInfo: {
    userId?: string | null;
    email?: string | null;
    emailVerified?: boolean | null;
    isAnonymous?: boolean | null;
    tenantId?: string | null;
    providerInfo?: {
      providerId?: string | null;
      email?: string | null;
    }[];
  };
}

export function handleFirestoreError(
  error: unknown,
  operationType: OperationType,
  path: string | null
): never {
  const errInfo: FirestoreErrorInfo = {
    error: error instanceof Error ? error.message : String(error),
    authInfo: {
      userId: auth.currentUser?.uid,
      email: auth.currentUser?.email,
      emailVerified: auth.currentUser?.emailVerified,
      isAnonymous: auth.currentUser?.isAnonymous,
      tenantId: auth.currentUser?.tenantId,
      providerInfo:
        auth.currentUser?.providerData?.map((provider) => ({
          providerId: provider.providerId,
          email: provider.email,
        })) || [],
    },
    operationType,
    path,
  };
  console.error("Firestore Error: ", JSON.stringify(errInfo));
  throw new Error(JSON.stringify(errInfo));
}
