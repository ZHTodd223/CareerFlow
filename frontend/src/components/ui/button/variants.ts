import { cva, type VariantProps } from 'class-variance-authority'

export const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[9px] text-sm font-medium transition-[color,background-color,border-color,box-shadow,transform] duration-150 outline-none focus-visible:ring-2 focus-visible:ring-[#6366F1]/35 focus-visible:ring-offset-2 focus-visible:ring-offset-white disabled:pointer-events-none disabled:opacity-45 active:translate-y-px [&_svg]:pointer-events-none [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        default: 'bg-[#6366F1] text-white shadow-[0_3px_10px_rgba(99,102,241,0.2)] hover:bg-[#5558E3]',
        outline: 'border border-[#D9DCF3] bg-white/75 text-[#444666] shadow-[0_1px_2px_rgba(36,36,56,0.03)] hover:border-[#C8CCF0] hover:bg-white hover:text-[#242438]',
        secondary: 'bg-[#EEF0FF] text-[#5459D9] hover:bg-[#E5E8FF]',
        ghost: 'text-[#666A80] hover:bg-[#EEF0F7] hover:text-[#242438]',
        link: 'text-[#6366F1] underline-offset-4 hover:underline',
      },
      size: {
        default: 'h-9 px-4 py-2',
        sm: 'h-8 rounded-[8px] px-3 text-xs',
        lg: 'h-10 rounded-[10px] px-5',
        icon: 'h-9 w-9',
        'icon-sm': 'h-8 w-8 rounded-[8px]',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  },
)

export type ButtonVariants = VariantProps<typeof buttonVariants>
