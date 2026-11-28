import { notFound } from "next/navigation";
import { ContinuousBoardPreview } from "@/components/tutor/ContinuousBoardPreview";

export default function Page() {
  if (process.env.NODE_ENV === "production") notFound();
  return <ContinuousBoardPreview />;
}
