import "./home.css";

import { LessonSetup } from "@/components/home/LessonSetup";
import { offeredDemoLessons } from "@/lib/dev/demoLessonStates";

/**
 * Read on every request: the demo catalogue is a file where the web app runs, and whether
 * each demo lesson is prepared is the lesson store's to say.
 */
export const dynamic = "force-dynamic";

/**
 * Two ways in: a demo lesson from the catalogue (`LIMITS.paths.demoCatalogue`), prepared on
 * the server so it starts at once, or a PDF of one's own, which the tutor's own model plans
 * before the first word (sections, board points, questions) and teaches from that plan.
 */
export default async function HomePage() {
  const demoLessons = await offeredDemoLessons();
  return (
    <main className="home">
      <div className="home-layout">
        <div className="home-intro">
          <a href="/" className="home-brand" aria-label="Shiftora.ai home">
            <span className="home-brand__wordmark">Shiftora.ai</span>
          </a>
          <h1>A personal tutor that explains, draws, and checks your understanding.</h1>
          <p>
            Learn through conversation. Work through your lesson on a shared board, ask questions,
            and practise at your pace.
          </p>
          <div className="home-lesson-note">
            <span className="home-lesson-rule" />
            A tutor you can interrupt.
            <br />
            Notes you can take with you.
          </div>
        </div>

        <div className="home-setup">
          <LessonSetup demoLessons={demoLessons} />
        </div>
      </div>
    </main>
  );
}
