import { useMemo, useState } from 'react'
import {
  outcomes,
  recommendBlueprint,
  type BlueprintChoice,
  type OutcomeId,
} from '../blueprint-data'
import { useBrowserValue } from '../lib/browser-value'

function isOutcomeId(value: string | null): value is OutcomeId {
  return outcomes.some((candidate) => candidate.id === value)
}

function choiceFromQuery(query: string): BlueprintChoice {
  const params = new URLSearchParams(query)
  const outcome = params.get('goal')
  const workload = params.get('workload')
  return {
    outcome: isOutcomeId(outcome) ? outcome : 'household',
    workload: workload === 'mixed' || workload === 'cluster' ? workload : 'one-host',
    irreplaceableData: params.get('data') !== 'disposable',
  }
}

const copyLabels = {
  idle: 'Copy as Markdown',
  copied: 'Copied as Markdown',
  failed: 'Could not copy. Try again.',
}

export function BlueprintBuilder() {
  const sharedQuery = useBrowserValue(() => window.location.search, '')
  const [picked, setPicked] = useState<BlueprintChoice | null>(null)
  const choice = useMemo(() => picked ?? choiceFromQuery(sharedQuery), [picked, sharedQuery])
  const [copyState, setCopyState] = useState<keyof typeof copyLabels>('idle')
  const recommendation = useMemo(() => recommendBlueprint(choice), [choice])

  const updateChoice = (nextChoice: BlueprintChoice) => {
    const params = new URLSearchParams()
    params.set('goal', nextChoice.outcome)
    params.set('workload', nextChoice.workload)
    params.set('data', nextChoice.irreplaceableData ? 'valuable' : 'disposable')
    window.history.replaceState(null, '', `${window.location.pathname}?${params.toString()}`)
    setPicked(nextChoice)
  }

  const copyMarkdown = async () => {
    const markdown = [
      `## ${recommendation.foundation}`,
      '',
      recommendation.caution,
      '',
      `- Outcome: ${recommendation.outcome.title}`,
      `- Start with: ${recommendation.outcome.start}`,
      `- Next: ${recommendation.outcome.next}`,
      '',
      ...recommendation.sequence.map((step, index) => `${index + 1}. ${step}`),
      '',
      `Blueprint: ${window.location.href}`,
    ].join('\n')
    try {
      await navigator.clipboard.writeText(markdown)
      setCopyState('copied')
    } catch {
      setCopyState('failed')
    }
    window.setTimeout(() => setCopyState('idle'), 1800)
  }

  return (
    <div className="builder-console">
      <div className="builder-questions">
        <fieldset>
          <legend><span>01</span> What outcome justifies this lab?</legend>
          <div className="outcome-options">
            {outcomes.map((outcome) => (
              <label key={outcome.id} className={choice.outcome === outcome.id ? 'is-selected' : ''}>
                <input
                  type="radio"
                  name="outcome"
                  value={outcome.id}
                  checked={choice.outcome === outcome.id}
                  onChange={() => updateChoice({ ...choice, outcome: outcome.id })}
                />
                <span>{outcome.eyebrow}</span>
                <strong>{outcome.title}</strong>
                <small>{outcome.promise}</small>
              </label>
            ))}
          </div>
        </fieldset>

        <div className="choice-row">
          <fieldset>
            <legend><span>02</span> What must the platform do?</legend>
            {[
              ['one-host', 'Containers on one host'],
              ['mixed', 'Mixed VMs, passthrough, or isolation'],
              ['cluster', 'An explicit multi-node or Kubernetes goal'],
            ].map(([value, label]) => (
              <label key={value}>
                <input
                  type="radio"
                  name="workload"
                  checked={choice.workload === value}
                  onChange={() => updateChoice({ ...choice, workload: value as BlueprintChoice['workload'] })}
                />
                {label}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend><span>03</span> Can the data be recreated?</legend>
            <label>
              <input
                type="radio"
                name="data"
                checked={choice.irreplaceableData}
                onChange={() => updateChoice({ ...choice, irreplaceableData: true })}
              />
              No. Recovery is part of day one.
            </label>
            <label>
              <input
                type="radio"
                name="data"
                checked={!choice.irreplaceableData}
                onChange={() => updateChoice({ ...choice, irreplaceableData: false })}
              />
              Yes. Document how to rebuild it.
            </label>
          </fieldset>
        </div>
      </div>

      <section className="recommendation" aria-live="polite">
        <div className="recommendation-lead">
          <p className="eyebrow">Your starting architecture</p>
          <h2>{recommendation.foundation}</h2>
          <p>{recommendation.caution}</p>
          <dl>
            <dt className="eyebrow">Outcome</dt>
            <dd>{recommendation.outcome.title}</dd>
            <dt className="eyebrow">Start with</dt>
            <dd>{recommendation.outcome.start}</dd>
            <dt className="eyebrow">Next</dt>
            <dd>{recommendation.outcome.next}</dd>
          </dl>
          <button type="button" onClick={() => void copyMarkdown()}>
            {copyLabels[copyState]}
          </button>
        </div>
        <ol>
          {recommendation.sequence.map((step) => <li key={step}>{step}</li>)}
        </ol>
      </section>
    </div>
  )
}
