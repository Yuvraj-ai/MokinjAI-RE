import { motion, useReducedMotion, type TargetAndTransition } from 'framer-motion'
import { cn } from '../../lib/utils'

// framer-motion animates vendor-prefixed CSS properties but its types do not list them.
const SWEEP = { WebkitMaskPosition: ['100% 0%', '-100% 0%'] } as unknown as TargetAndTransition

const GRADIENT = 'linear-gradient(90deg, transparent 0%, black 50%, transparent 100%)'

interface TextShimmerProps {
  /** The word shown; also the accessible label. */
  text?: string
  className?: string
}

/**
 * A word with a highlight sweeping across it. A muted base layer sits under an overlay in
 * the full text colour that a moving mask reveals. Both colours are theme tokens, so it
 * follows light and dark. With reduced motion it is plain static text.
 */
export default function TextShimmer({ text = 'Thinking', className }: TextShimmerProps) {
  const reduced = useReducedMotion()
  return (
    <span role="status" aria-label={text} className={cn('relative inline-block font-medium text-ink-muted', className)}>
      <span aria-hidden="true">{text}</span>
      {!reduced && (
        <motion.span
          aria-hidden="true"
          className="absolute inset-0 text-ink"
          style={{
            WebkitMaskImage: GRADIENT,
            maskImage: GRADIENT,
            WebkitMaskSize: '200% 100%',
            maskSize: '200% 100%',
          }}
          animate={SWEEP}
          transition={{ duration: 1.5, repeat: Infinity, ease: 'linear' }}
        >
          {text}
        </motion.span>
      )}
    </span>
  )
}
