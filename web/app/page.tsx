import { redirect } from "next/navigation";

// The console's front page is the exceptions queue; signing in is checked there.
export default function Home() {
  redirect("/exceptions");
}
