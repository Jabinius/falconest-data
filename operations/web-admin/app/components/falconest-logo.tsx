import type { SVGProps } from "react";

export function FalconestLogo({
  title = "Falconest Doc Ops",
  ...props
}: SVGProps<SVGSVGElement> & { title?: string }) {
  return (
    <svg
      {...props}
      viewBox="0 0 48 48"
      role="img"
      aria-labelledby="falconest-logo-title"
      xmlns="http://www.w3.org/2000/svg"
    >
      <title id="falconest-logo-title">{title}</title>
      <rect
        x="1.5"
        y="1.5"
        width="45"
        height="45"
        rx="14"
        fill="#111412"
        stroke="#354039"
        strokeWidth="1.5"
      />
      <path
        d="M13 11h23v5H19v6h14v5H19v11h-6V11Z"
        fill="#c9ff3d"
      />
      <path
        d="M28 30.5 38.5 20l4.5 4.5-10.5 10.5L28 30.5Z"
        fill="#c9ff3d"
        opacity=".86"
      />
      <path
        d="M11 38c7.5-4.2 16.4-4.1 26.5.1"
        fill="none"
        stroke="#8fc815"
        strokeLinecap="round"
        strokeWidth="2"
      />
    </svg>
  );
}
