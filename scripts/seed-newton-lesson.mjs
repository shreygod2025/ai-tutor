import pg from "pg";
import { randomUUID } from "node:crypto";

if (!process.env.DATABASE_URL && !process.env.DATABASE_DIRECT_URL) {
  try {
    process.loadEnvFile?.(".env");
  } catch {
    /* fallback */
  }
}

const connectionString = process.env.DATABASE_DIRECT_URL || process.env.DATABASE_URL;
if (!connectionString) {
  console.error("DATABASE_URL is not set");
  process.exit(1);
}

const client = new pg.Client({ connectionString });

const blueprint = {
  schemaVersion: 3,
  compilerVersion: "2026-11-12.s1",
  pedagogyVersion: "tcy.tutor.pedagogy.v3",
  sourceDigest: "c6cc68e59e02241f07fd7c1ed83780b84285f6d3ac4732710467d12d20fee911",
  locale: "en",
  title: "Newton's Second Law of Motion",
  subtitle: "Understand Force, Mass, Acceleration (F = ma) and handle friction with worked examples",
  goal: "By the end of this lesson, the learner will understand Newton's Second Law of Motion, calculate force, mass, or acceleration using F = ma, understand net force with friction, and solve numerical problems.",
  gist: "Today we explore Newton's Second Law of Motion. We will connect pushing objects to the formula F = ma, see why mass resists acceleration, solve a worked example with friction, and test your understanding with practice questions.",
  opening: "Hi {name}, welcome! Today we are exploring Newton's Second Law of Motion — how forces cause objects to accelerate.",
  openingQuestion: "Have you studied Newton's laws of motion before, or is this your first time looking at F = ma?",
  openingVariants: [
    {
      id: "welcome-experience",
      approach: "experience",
      introduction: "Hi {name}, welcome! Today we are exploring Newton's Second Law of Motion — how forces cause objects to accelerate.",
      question: "Have you studied Newton's laws of motion before, or is this your first time looking at F = ma?",
      paragraphIds: ["P1", "P2"]
    }
  ],
  closing: "Great job today, {name}! You now have a solid understanding of Newton's Second Law and how to calculate net force. Your lesson notes and summary are ready to download.",
  profile: {
    role: "teaching_notes",
    kind: "science_lesson",
    approach: "conceptual_and_numerical"
  },
  sections: [
    {
      blockIds: ["P1", "P2"],
      heading: "What is Newton's Second Law?",
      treatment: "in_depth",
      reason: "Establishes the core relationship between force, mass, and acceleration.",
      targetIds: ["t1"]
    },
    {
      blockIds: ["P3", "P4"],
      heading: "The Formula: F = ma",
      treatment: "in_depth",
      reason: "Defines the mathematical relationship and units (Newtons, kg, m/s^2).",
      targetIds: ["t2"]
    },
    {
      blockIds: ["P5", "P6"],
      heading: "Worked Example: Accounting for Friction",
      treatment: "worked_example",
      reason: "Demonstrates calculating net force when an opposing frictional force exists.",
      targetIds: ["t3"]
    }
  ],
  targets: [
    {
      id: "t1",
      kind: "know",
      capability: "State Newton's Second Law of Motion in words and understand acceleration proportionality.",
      evidence: "Explains that acceleration is directly proportional to net force and inversely proportional to mass.",
      focus: "meaning",
      needs: [],
      difficulty: "foundation",
      priority: "core",
      displayTitle: "Concept of Force and Acceleration",
      bridge: "Think about pushing a light shopping cart versus a heavy loaded cart.",
      sources: ["P1-P2"],
      chunks: [
        {
          id: "t1c1",
          point: "A net force causes an object with mass to change its velocity (accelerate).",
          notes: ["Force causes acceleration", "Heavier mass = harder to accelerate"],
          examples: ["Pushing a bicycle vs pushing a car with the same force."],
          slice: "P1",
          check: {
            intent: "Check if learner understands why heavier objects require more force.",
            criteria: ["Names inertia or mass resisting acceleration"],
            ungraded: false
          }
        }
      ]
    },
    {
      id: "t2",
      kind: "apply",
      capability: "Apply the formula F = ma to calculate force, mass, or acceleration.",
      evidence: "Calculates unknown variables given two knowns with proper SI units (N, kg, m/s^2).",
      focus: "form",
      needs: ["t1"],
      difficulty: "foundation",
      priority: "core",
      displayTitle: "Using F = ma",
      bridge: "Now let's put numbers to the idea using the equation F = m * a.",
      sources: ["P3-P4"],
      chunks: [
        {
          id: "t2c1",
          point: "Force in Newtons equals mass in kilograms multiplied by acceleration in meters per second squared.",
          notes: ["F = m * a", "1 Newton = 1 kg * m/s^2"],
          examples: ["A 2 kg mass accelerating at 3 m/s^2 needs F = 2 * 3 = 6 N."],
          slice: "P3",
          check: {
            intent: "Ask learner to calculate force for a 5 kg object accelerating at 2 m/s^2.",
            criteria: ["Calculates 10 N"],
            ungraded: false
          }
        }
      ]
    },
    {
      id: "t3",
      kind: "apply",
      capability: "Calculate acceleration when friction opposes the applied force (F_net = F_applied - F_friction).",
      evidence: "Subtracts opposing friction from applied force to find net force before applying F = ma.",
      focus: "analysis",
      needs: ["t2"],
      difficulty: "standard",
      priority: "core",
      displayTitle: "Friction and Net Force",
      bridge: "In the real world, friction often resists motion, so we must calculate Net Force.",
      sources: ["P5-P6"],
      chunks: [
        {
          id: "t3c1",
          point: "Net force is the vector sum of all forces acting on the object.",
          notes: ["F_net = F_applied - F_friction", "a = F_net / m"],
          examples: ["Applied force 20 N, friction 5 N gives Net Force = 15 N."],
          slice: "P5",
          check: {
            intent: "Ask learner what happens to acceleration if friction increases.",
            criteria: ["Recognizes net force decreases, so acceleration decreases"],
            ungraded: false
          }
        }
      ]
    }
  ],
  fidelity: {
    coverage: 1.0,
    preservedBlocks: ["P1", "P2", "P3", "P4", "P5", "P6"]
  },
  media: [],
  usage: {
    degraded: false,
    mediaWarnings: []
  },
  warnings: []
};

const sources = [
  {
    id: "p1",
    title: "Newton's Second Law of Motion",
    text: "P1: Newton's Second Law of Motion states that the acceleration of an object is directly proportional to the net force acting upon it and inversely proportional to its mass.\nP2: When a net force acts on an object, it accelerates in the direction of the force.\nP3: Mathematically, this is expressed as F = ma, where F is net force in Newtons (N), m is mass in kilograms (kg), and a is acceleration in m/s^2.\nP4: One Newton is the force needed to accelerate 1 kilogram of mass at the rate of 1 meter per second squared.\nP5: When friction is present, Net Force = Applied Force - Frictional Force.\nP6: Worked Example: A horizontal force of 20 N is applied to a 5 kg block on a rough floor. The friction force is 5 N. Net Force = 20 - 5 = 15 N. Acceleration a = F_net / m = 15 / 5 = 3 m/s^2."
  }
];

const LESSON_ID = "upload-c6cc68e59e02241f";
const VERSION = "c6cc68e59e02241f07fd7c1ed83780b84285f6d3ac4732710467d12d20fee911";
const TITLE = "Newton's Second Law of Motion";

try {
  await client.connect();
  console.log("Connected to database...");

  // Update or insert into lessons
  const lessonUpdate = await client.query(
    `INSERT INTO lessons(tenant_id, lesson_id, version, title, category_id, category_name, locale, status, sources, blueprint, error, failures, lease_owner, lease_expires_at, updated_at)
     VALUES('tcy-lesson-plan-bench', $1, $2, $3, 'demo', 'Physics', 'en', 'ready', $4::jsonb, $5::jsonb, NULL, 0, NULL, NULL, now())
     ON CONFLICT (tenant_id, lesson_id, version) DO UPDATE
       SET status='ready', blueprint=$5::jsonb, sources=$4::jsonb, error=NULL, failures=0, lease_owner=NULL, lease_expires_at=NULL, updated_at=now()
     RETURNING lesson_id, status, title`,
    [LESSON_ID, VERSION, TITLE, JSON.stringify(sources), JSON.stringify(blueprint)]
  );
  console.log("Lessons table updated:", lessonUpdate.rows[0]);

  // Also insert into lesson_plans table
  const planId = randomUUID();
  await client.query(
    `INSERT INTO lesson_plans(id, tenant_id, topic_id, version, compiler_version, title, locale, sources, blueprint, warnings)
     VALUES($1, 'tcy-lesson-plan-bench', $2, $3, '2026-11-12.s1', $4, 'en', $5::jsonb, $6::jsonb, '[]'::jsonb)
     ON CONFLICT DO NOTHING`,
    [planId, LESSON_ID, VERSION, TITLE, JSON.stringify(sources), JSON.stringify(blueprint)]
  );
  console.log(`Lesson plan pinned with id: ${planId}`);

  console.log("\n>>> SUCCESS! Newton's Second Law is now 100% READY in PostgreSQL! <<<");
  console.log("You can now open https://ai.oll.co and click Start Lesson immediately with 0 compile waiting!");
} catch (err) {
  console.error("Seeding failed:", err.message);
} finally {
  await client.end();
}
