	.file	"count.c"
	.option nopic
	.attribute arch, "rv32i2p1"
	.attribute unaligned_access, 0
	.attribute stack_align, 16
	.text
	.align	2
	.type	read_switches, @function
read_switches:
	li	a5,-14680064
	lw	a0,64(a5)
	andi	a0,a0,1023
	ret
	.size	read_switches, .-read_switches
	.align	2
	.type	digit_to_seg7, @function
digit_to_seg7:
	li	a4,5
	mv	a5,a0
	beq	a0,a4,.L6
	bgtu	a0,a4,.L5
	li	a4,3
	li	a0,176
	beq	a5,a4,.L3
	li	a4,4
	li	a0,153
	beq	a5,a4,.L3
	li	a4,1
	li	a0,249
	beq	a5,a4,.L3
	li	a4,2
	li	a0,164
	bne	a5,a4,.L14
.L3:
	ret
.L5:
	li	a4,8
	li	a0,128
	beq	a5,a4,.L3
	li	a4,9
	li	a0,144
	beq	a5,a4,.L3
	li	a4,6
	li	a0,130
	beq	a5,a4,.L3
	li	a0,248
	ret
.L6:
	li	a0,146
	ret
.L14:
	li	a0,192
	ret
	.size	digit_to_seg7, .-digit_to_seg7
	.align	2
	.type	display_number, @function
display_number:
	addi	sp,sp,-32
	sw	ra,28(sp)
	sw	s0,24(sp)
	sw	s1,20(sp)
	sw	s2,16(sp)
	sw	s3,12(sp)
	sw	s4,8(sp)
	sw	s5,4(sp)
	bne	a0,zero,.L16
	call	digit_to_seg7
	li	s0,1
	li	a5,3
	mv	s3,a0
	li	s4,0
	li	s2,0
	li	s1,8
	li	a0,255
	bgt	s0,a5,.L18
.L27:
	sll	a0,a0,s1
	or	s3,s3,a0
	addi	s0,s0,1
	addi	s1,s1,8
	li	a3,3
	li	a4,255
	beq	s2,zero,.L21
.L28:
	mv	a0,s2
	li	a1,10
	call	__udivsi3
	mv	s5,s2
	mv	s2,a0
.L22:
	li	a1,10
	mv	a0,s5
	call	__umodsi3
	call	digit_to_seg7
	li	a5,3
	ble	s0,a5,.L27
.L18:
	addi	a5,s1,-32
	sll	a0,a0,a5
	addi	s0,s0,1
	li	a5,6
	or	s4,s4,a0
	beq	s0,a5,.L20
.L30:
	addi	s1,s1,8
	li	s0,5
	li	a3,3
	li	a4,255
	bne	s2,zero,.L28
.L21:
	sll	a5,a4,s1
	bgt	s0,a3,.L23
.L29:
	addi	s1,s1,8
	addi	s0,s0,1
	or	s3,s3,a5
	sll	a5,a4,s1
	ble	s0,a3,.L29
.L23:
	addi	a5,s1,-32
	li	a0,255
	sll	a0,a0,a5
	addi	s0,s0,1
	li	a5,6
	or	s4,s4,a0
	bne	s0,a5,.L30
.L20:
	lw	ra,28(sp)
	lw	s0,24(sp)
	li	a4,-14680064
	sw	s3,32(a4)
	sw	s4,48(a4)
	lw	s1,20(sp)
	lw	s2,16(sp)
	lw	s3,12(sp)
	lw	s4,8(sp)
	lw	s5,4(sp)
	addi	sp,sp,32
	jr	ra
.L16:
	li	a1,10
	mv	s5,a0
	call	__udivsi3
	mv	s2,a0
	li	s1,0
	li	s0,0
	li	s4,0
	li	s3,0
	j	.L22
	.size	display_number, .-display_number
	.align	2
	.type	delay.constprop.0, @function
delay.constprop.0:
	li	a3,24576
	addi	a3,a3,424
	li	a5,1000
.L32:
	mv	a4,a3
 #APP
# 67 "dual_core/count.c" 1
	1: addi a4, a4, -1 
   bnez a4, 1b     

# 0 "" 2
 #NO_APP
	addi	a5,a5,-1
	bne	a5,zero,.L32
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
	sw	ra,12(sp)
	li	s1,999424
	call	read_switches
	mv	s0,a0
	addi	s1,s1,576
.L35:
	mv	a0,s0
	addi	s0,s0,1
	call	display_number
	call	delay.constprop.0
	bne	s0,s1,.L35
	li	s0,0
	j	.L35
	.size	main, .-main
	.globl	__umodsi3
	.globl	__udivsi3
	.ident	"GCC: (xPack GNU RISC-V Embedded GCC x86_64) 14.2.0"
	.section	.note.GNU-stack,"",@progbits
