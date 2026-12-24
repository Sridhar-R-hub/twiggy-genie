"use client";

import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { motion } from "motion/react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "../lib/utils";

const buttonVariants = cva("btn", {
  variants: { variant: { default: "", outline: "outline", ghost: "ghost" },
    size: { default: "", small: "small" } },
  defaultVariants: { variant: "default", size: "default" },
});

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> &
  VariantProps<typeof buttonVariants> & { asChild?: boolean };

export function Button({ className, variant, size, asChild = false, ...props }: ButtonProps) {
  const Component = asChild ? Slot : "button";
  return <Component className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return <motion.section initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.16 }}
    className={cn("card", className)}>{children}</motion.section>;
}

export function Badge({ children }: { children: ReactNode }) {
  return <span className="badge">{children}</span>;
}
