	.file	"fib.c"
	.option nopic
	.attribute arch, "rv32i2p1"
	.attribute unaligned_access, 0
	.attribute stack_align, 16
	.text
	.align	2
	.type	fib, @function
fib:
	addi	sp,sp,-16
	sw	s0,8(sp)
	sw	ra,12(sp)
	li	a5,1
	mv	s0,a0
	bleu	a0,a5,.L2
	addi	a0,a0,-1
	call	fib
	mv	a5,a0
	addi	a0,s0,-2
	mv	s0,a5
	call	fib
	add	s0,s0,a0
.L2:
	lw	ra,12(sp)
	mv	a0,s0
	lw	s0,8(sp)
	addi	sp,sp,16
	jr	ra
	.size	fib, .-fib
	.align	2
	.type	delay.constprop.0, @function
delay.constprop.0:
	li	a3,24576
	addi	a3,a3,424
	li	a5,2000
.L6:
	mv	a4,a3
 #APP
# 54 "dual_core/fib.c" 1
	1: addi a4, a4, -1 
   bnez a4, 1b     

# 0 "" 2
 #NO_APP
	addi	a5,a5,-1
	bne	a5,zero,.L6
	ret
	.size	delay.constprop.0, .-delay.constprop.0
	.section	.text.startup,"ax",@progbits
	.align	2
	.globl	main
	.type	main, @function
main:
	addi	sp,sp,-16
	sw	s0,8(sp)
	sw	s1,4(sp)
	sw	s2,0(sp)
	sw	ra,12(sp)
	li	s0,0
	li	s2,1023
	li	s1,-14680064
	j	.L10
.L11:
	li	s0,1
	li	a0,1023
.L9:
	sw	a0,0(s1)
	call	delay.constprop.0
.L10:
	mv	a0,s0
	call	fib
	bgtu	a0,s2,.L11
	xori	a0,a0,1023
	addi	s0,s0,1
	j	.L9
	.size	main, .-main
	.ident	"GCC: (xPack GNU RISC-V Embedded GCC x86_64) 14.2.0"
	.section	.note.GNU-stack,"",@progbits
