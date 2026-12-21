import { cva, type VariantProps } from 'class-variance-authority'

export const badgeVariants = cva(
  'inline-flex items-center whitespace-nowrap rounded-[6px] px-2 py-[3px] text-[10.5px] font-medium leading-none',
  {
    variants: {
      variant: {
        brand: 'bg-[#ECEEFF] text-[#5B60D9]',
        amber: 'bg-[#FFF3DF] text-[#B77A22]',
        rose: 'bg-[#FFE8EA] text-[#C65B66]',
        secondary: 'bg-[#F1F2F7] text-[#6D7085]',
        outline: 'border border-[#E3E5EF] text-[#717589]',
      },
    },
    defaultVariants: {
      variant: 'brand',
    },
  },
)

export type BadgeVariants = VariantProps<typeof badgeVariants>
